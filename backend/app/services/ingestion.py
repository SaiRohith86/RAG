"""Background ingestion: parse -> chunk -> embed -> index, with status tracking.

Without Redis, jobs run on an in-process thread pool. With REDIS_URL set,
jobs are pushed to a Redis queue and run by ``python -m backend.app.worker``
(see worker.py). If Redis is configured but unreachable, scheduling falls
back to the thread pool so uploads never fail because Redis is down.

Reindexing is atomic with respect to the existing index: the file is parsed,
chunked and embedded BEFORE any chunk rows or vectors are touched, so a
failure (e.g. the stored file is missing) leaves the previously indexed
chunks/vectors intact and searchable.
"""
import logging
import threading
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

from sqlmodel import Session, delete, select

from backend.app.config import get_settings
from backend.app.database import get_engine
from backend.app.models import Chunk, Document
from backend.app.services.chunking import chunk_pages
from backend.app.services.embeddings import get_embedding_provider
from backend.app.services.keyword_search import bm25_service
from backend.app.services.parsing import parse_file
from backend.app.services.redis_client import get_redis, publish_bm25_reload
from backend.app.services.vector_store import get_vector_store

log = logging.getLogger(__name__)

# One ingestion at a time by default (INGESTION_WORKERS): concurrent
# ingestions each hold an embedding + Chroma working set, which is what
# OOM-kills a 512 MB instance. Extra uploads simply queue.
_executor = ThreadPoolExecutor(
    max_workers=max(1, get_settings().INGESTION_WORKERS), thread_name_prefix="ingest")

# In-process dedupe: the same document must never ingest twice at once in
# one process (double reindex click, upload + startup recovery, Redis
# fallback racing the queue). Concurrent runs delete/re-add each other's
# chunk rows and vectors. Cross-process duplicates are prevented by the
# Redis queue dedupe; this covers thread-pool mode and direct calls.
_inflight: set[int] = set()
_inflight_lock = threading.Lock()


def _claim_ingestion(document_id: int) -> bool:
    with _inflight_lock:
        if document_id in _inflight:
            return False
        _inflight.add(document_id)
        return True


def _release_ingestion(document_id: int) -> None:
    with _inflight_lock:
        _inflight.discard(document_id)

# Redis keys for the optional queue mode (see backend/app/worker.py).
QUEUE_KEY = "rag:ingestion:queue"
PROCESSING_KEY = "rag:ingestion:processing"
ATTEMPTS_KEY = "rag:ingestion:attempts"


def resolve_stored_path(stored_path: str, upload_dir: Path) -> Path:
    """Resolve a Document.stored_path to a filesystem path.

    New uploads store just the filename (relative to upload_dir), so the
    database stays valid when the app folder moves. Legacy rows hold an
    absolute path from wherever the app ran at upload time; if that path no
    longer exists (app moved to a new folder/machine), fall back to the
    same filename inside the current upload_dir.
    """
    if not stored_path:
        return upload_dir / ""
    # Basename that also splits Windows separators, so a legacy
    # 'C:\\Projects\\RAG\\data\\uploads\\x.txt' resolves on any OS.
    name = stored_path.replace("\\", "/").rstrip("/").rsplit("/", 1)[-1]
    path = Path(stored_path)
    if path.is_absolute() and path.exists():
        return path
    return upload_dir / name


def _set_status(session: Session, doc: Document, status: str, error: str | None = None) -> None:
    doc.status = status
    doc.error_message = error
    session.add(doc)
    session.commit()
    session.refresh(doc)


def ingest_document(document_id: int) -> None:
    if not _claim_ingestion(document_id):
        log.info("Document %s already ingesting in this process; skipping duplicate", document_id)
        return
    try:
        _ingest_document(document_id)
    finally:
        _release_ingestion(document_id)


def _ingest_document(document_id: int) -> None:
    s = get_settings()
    with Session(get_engine()) as session:
        doc = session.get(Document, document_id)
        if not doc:
            return
        old_ids = list(session.exec(
            select(Chunk.id).where(Chunk.document_id == doc.id)).all())
        had_index = bool(old_ids)
        streamed_ids: list[str] = []  # vectors written batch-by-batch (new docs)
        try:
            # Phase 1: parse + chunk + embed. Nothing existing is mutated
            # yet, so any failure here preserves the current index. A
            # document that already has an index keeps status "indexed"
            # throughout, so it stays searchable during the reindex.
            if not had_index:
                _set_status(session, doc, "parsing")

            def _ocr_started(n_pages: int) -> None:
                # Scanned pages found: OCR is the slow part (seconds per
                # page), so say so instead of sitting on "parsing".
                log.info("Document %s: OCR-ing %d scanned page(s)", doc.id, n_pages)
                if not had_index:
                    _set_status(session, doc, "ocr")

            pages = parse_file(resolve_stored_path(doc.stored_path, s.upload_dir),
                               on_ocr_start=_ocr_started)

            if not had_index:
                _set_status(session, doc, "chunking")
            chunks = chunk_pages(pages, s.CHUNK_SIZE, s.CHUNK_OVERLAP)
            del pages  # full text no longer needed once chunked
            rows = [
                Chunk(id=f"{doc.id}_{c.index}", document_id=doc.id, text=c.text,
                      page_number=c.page_number, section_title=c.section_title)
                for c in chunks
            ]
            del chunks
            provider = get_embedding_provider()
            batch = max(1, s.EMBED_BATCH_SIZE)
            embeddings: list = []
            if had_index:
                # Reindex: embed everything BEFORE touching the existing
                # index (atomic swap below), in small batches so the
                # embedding model's working set stays flat.
                for i in range(0, len(rows), batch):
                    embeddings.extend(
                        provider.embed([r.text for r in rows[i:i + batch]]))
            else:
                # New document: stream embed -> store batch by batch, so
                # we never hold every embedding (or a 256-wide Chroma
                # upsert) in memory at once. On failure the partially
                # written vectors are removed in the except block.
                _set_status(session, doc, "indexing")
                store = get_vector_store()
                for i in range(0, len(rows), batch):
                    part = rows[i:i + batch]
                    store.add(
                        ids=[r.id for r in part],
                        embeddings=provider.embed([r.text for r in part]),
                        texts=[r.text for r in part],
                        metadatas=[{"document_id": doc.id,
                                    "page_number": r.page_number,
                                    "filename": doc.filename} for r in part],
                        batch_size=batch,
                    )
                    streamed_ids.extend(r.id for r in part)

            # Phase 2: swap the index. Upsert new vectors first, then
            # replace the chunk rows, then drop vectors whose chunk ids no
            # longer exist (chunk count shrank).
            # The document may have been deleted while phase 1 ran; abort
            # instead of resurrecting chunk rows/vectors for a gone doc.
            session.expire_all()
            if session.get(Document, document_id) is None:
                log.warning("Document %s deleted during ingestion; aborting swap", document_id)
                if streamed_ids:
                    get_vector_store().delete_ids(streamed_ids)
                return
            doc = session.get(Document, document_id)
            store = get_vector_store()
            if had_index and rows:
                store.add(
                    ids=[r.id for r in rows],
                    embeddings=embeddings,
                    texts=[r.text for r in rows],
                    metadatas=[{"document_id": doc.id, "page_number": r.page_number,
                                "filename": doc.filename} for r in rows],
                    batch_size=max(1, s.EMBED_BATCH_SIZE),
                )
                del embeddings
            session.exec(delete(Chunk).where(Chunk.document_id == doc.id))
            session.add_all(rows)
            doc.chunk_count = len(rows)
            session.add(doc)
            session.commit()
            stale_ids = [cid for cid in old_ids if cid not in {r.id for r in rows}]
            if stale_ids:
                store.delete_ids(stale_ids)
            _set_status(session, doc, "indexed")
            bm25_service.reload_index(session)
            publish_bm25_reload()  # other processes (API) refresh their BM25 index
            log.info("Indexed document %s (%s) into %d chunks", doc.id, doc.filename, len(rows))
        except Exception as exc:  # any failure marks the document, never crashes the worker
            log.exception("Ingestion failed for document %s", document_id)
            session.rollback()
            if streamed_ids:
                # New doc failed mid-stream: remove the partial vectors so
                # a retry starts clean and nothing half-indexed is cited.
                try:
                    get_vector_store().delete_ids(streamed_ids)
                except Exception:
                    log.exception("Could not clean partial vectors for document %s",
                                  document_id)
            doc = session.get(Document, document_id)
            if doc:
                if had_index:
                    # Old chunks/vectors are untouched; keep the document
                    # searchable and surface the error alongside it.
                    _set_status(session, doc, "indexed",
                                f"Reindex failed (previous index kept): {exc}"[:500])
                else:
                    _set_status(session, doc, "failed", str(exc)[:500])
            publish_bm25_reload()


def enqueue_ingestion(document_id: int, client=None) -> bool:
    """Push a job onto the Redis queue. Returns False if Redis is unavailable.

    Duplicate queue entries for the same document are skipped (the API
    re-queues interrupted documents on startup, which could otherwise
    enqueue a job the worker is already running).
    """
    client = client if client is not None else get_redis()
    if client is None:
        return False
    job = str(document_id)
    try:
        if job in client.lrange(QUEUE_KEY, 0, -1) or job in client.lrange(PROCESSING_KEY, 0, -1):
            log.info("Document %s already queued; skipping duplicate job", document_id)
            return True
        client.rpush(QUEUE_KEY, job)
        return True
    except Exception as exc:
        log.warning("Could not enqueue ingestion for document %s (%s); "
                    "falling back to in-process indexing", document_id, exc)
        return False


def schedule_ingestion(document_id: int, sync: bool = False) -> None:
    if sync:
        ingest_document(document_id)
    elif enqueue_ingestion(document_id):
        log.info("Queued ingestion for document %s on Redis", document_id)
    else:
        _executor.submit(ingest_document, document_id)
