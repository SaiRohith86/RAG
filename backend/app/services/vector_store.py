"""ChromaDB persistent vector store. Embeddings are computed by our provider, not by Chroma.

Multi-process note: in Redis mode the ingestion worker is a separate process
sharing this Chroma directory. If the worker indexes documents after this
process opened the collection, the cached HNSW segment reader goes stale and
queries fail with "Error creating hnsw segment reader: Nothing found on
disk". Two defences:

- ``refresh()`` recreates the client/collection handle; the app calls it when
  the worker publishes its post-indexing reload message (see main.py).
- Every operation retries once after a refresh if it hits that stale-segment
  error, as a backstop (e.g. the pub/sub message was missed).
"""
import logging
import threading
from typing import Callable, List, Optional, Tuple

from backend.app.config import get_settings

log = logging.getLogger(__name__)

# Message fragments of the stale-segment failure (chromadb InternalError).
_STALE_MARKERS = ("hnsw segment", "nothing found on disk", "segment reader")


def _is_stale_segment_error(exc: Exception) -> bool:
    msg = str(exc).lower()
    return any(marker in msg for marker in _STALE_MARKERS)


def _default_client_factory(path: str):
    import chromadb
    from chromadb.api.client import SharedSystemClient
    from chromadb.config import Settings as ChromaSettings

    # PersistentClient caches the underlying system per path in-process;
    # without clearing it, a "new" client reuses the stale segment reader.
    SharedSystemClient.clear_system_cache()
    return chromadb.PersistentClient(path=path, settings=ChromaSettings(anonymized_telemetry=False))


class VectorStore:
    def __init__(self, path: str, collection: str = "documents",
                 client_factory: Optional[Callable[[str], object]] = None) -> None:
        self._path = path
        self._name = collection
        self._factory = client_factory or _default_client_factory
        self._lock = threading.RLock()
        self._client = None
        self._col = None
        self._open()

    def _open(self) -> None:
        self._client = self._factory(self._path)
        self._col = self._client.get_or_create_collection(
            self._name, metadata={"hnsw:space": "cosine"}, embedding_function=None)

    def refresh(self) -> None:
        """Recreate the client/collection handle (another process wrote)."""
        with self._lock:
            self._open()
            log.info("Vector store handle refreshed")

    def _run(self, op_name: str, fn):
        """Run fn(collection) under the lock; on a stale-segment error,
        refresh the handle and retry exactly once."""
        with self._lock:
            try:
                return fn(self._col)
            except Exception as exc:
                if not _is_stale_segment_error(exc):
                    raise
                log.warning("Stale Chroma segment on %s (%s); refreshing handle and retrying",
                            op_name, exc)
                self._open()
                return fn(self._col)

    def add(self, ids: List[str], embeddings: List[List[float]], texts: List[str],
            metadatas: List[dict], batch_size: int = 64) -> None:
        # Small upsert batches: Chroma converts each batch to numpy and
        # updates the HNSW index, so batch size is peak-memory, not just
        # throughput. 64 keeps that working set small on 512 MB instances.
        step = max(1, batch_size)

        def _add(col):
            for i in range(0, len(ids), step):
                col.upsert(ids=ids[i:i + step], embeddings=embeddings[i:i + step],
                           documents=texts[i:i + step], metadatas=metadatas[i:i + step])
        self._run("add", _add)

    def query(self, embedding: List[float], k: int) -> List[Tuple[str, float]]:
        def _query(col):
            n = col.count()
            if n == 0:
                return []
            res = col.query(query_embeddings=[embedding], n_results=min(k, n), include=["distances"])
            return [(cid, 1.0 - float(d)) for cid, d in zip(res["ids"][0], res["distances"][0])]
        return self._run("query", _query)

    def get_embeddings(self, ids: List[str]) -> dict:
        if not ids:
            return {}

        def _get(col):
            res = col.get(ids=ids, include=["embeddings"])
            return {cid: list(map(float, emb)) for cid, emb in zip(res["ids"], res["embeddings"])}
        return self._run("get_embeddings", _get)

    def delete_document(self, document_id: int) -> None:
        self._run("delete_document", lambda col: col.delete(where={"document_id": document_id}))

    def delete_ids(self, ids: List[str]) -> None:
        """Delete specific vectors (stale chunk ids after a reindex shrank)."""
        if not ids:
            return

        def _delete(col):
            for i in range(0, len(ids), 256):
                col.delete(ids=ids[i:i + 256])
        self._run("delete_ids", _delete)

    def count(self) -> int:
        return self._run("count", lambda col: col.count())

    def reset(self) -> None:
        with self._lock:
            try:
                self._client.delete_collection(self._name)
            except Exception as exc:
                if not _is_stale_segment_error(exc):
                    raise
                log.warning("Stale Chroma segment on reset (%s); refreshing handle and retrying", exc)
                self._open()
                self._client.delete_collection(self._name)
            self._col = self._client.get_or_create_collection(
                self._name, metadata={"hnsw:space": "cosine"}, embedding_function=None)


_store: Optional[VectorStore] = None
_lock = threading.Lock()


def get_vector_store() -> VectorStore:
    global _store
    with _lock:
        if _store is None:
            s = get_settings()
            s.ensure_dirs()
            _store = VectorStore(str(s.chroma_dir))
        return _store


def refresh_vector_store() -> None:
    """Refresh the singleton's handle if it exists (worker indexed a doc).

    No-op if the store was never opened in this process.
    """
    with _lock:
        store = _store
    if store is not None:
        store.refresh()


def reset_vector_store_singleton() -> None:
    global _store
    with _lock:
        _store = None
