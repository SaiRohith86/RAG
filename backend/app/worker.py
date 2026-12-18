"""Ingestion worker: processes document-indexing jobs from Redis.

Run it next to the API when ``REDIS_URL`` is set:

    python -m backend.app.worker

The API pushes document ids onto a Redis list; this process pops them
(one at a time) and runs the same ``ingest_document`` pipeline the
in-process thread pool uses, so document statuses
(uploaded -> parsing -> ocr -> chunking -> indexing -> indexed/failed) behave
identically. After each job it publishes a BM25-reload message so API
processes refresh their keyword index.

Crash safety: jobs are moved to a "processing" list while they run
(BLMOVE). If the worker dies mid-job, the job stays in that list and the
next worker start moves it back to the queue — jobs are not lost
silently. Re-running a job is safe: chunk rows are replaced and vectors
are upserted by id. A job that keeps raising unexpected errors is
retried up to MAX_ATTEMPTS times, then the document is marked failed.
(Normal ingestion errors never reach here: ``ingest_document`` catches
them and marks the document failed itself.)

Run ONE worker per data volume: ChromaDB is embedded (local disk), so
concurrent writers are not supported. Scale by running one worker with
PostgreSQL + a shared volume, or move vectors to a server (pgvector /
Chroma server) before adding more workers.

Shutdown: SIGTERM/SIGINT finish the current job, then exit.
"""
import logging
import signal
import threading
import time

from backend.app.config import get_settings
from backend.app.database import init_db
from backend.app.logging_setup import setup_logging
from backend.app.services.ingestion import (
    ATTEMPTS_KEY,
    PROCESSING_KEY,
    QUEUE_KEY,
    ingest_document,
)
from backend.app.services.redis_client import (
    get_blocking_redis,
    get_redis,
    publish_bm25_reload,
    worker_heartbeat,
)

try:  # redis is a hard dependency, but keep import failure non-fatal
    from redis.exceptions import TimeoutError as _RedisTimeoutError
except Exception:  # pragma: no cover
    _RedisTimeoutError = ()  # type: ignore[assignment]

log = logging.getLogger("enterprise_rag.worker")

MAX_ATTEMPTS = 3


def recover_processing(client) -> int:
    """Move jobs left in the processing list (worker crashed) back to the queue."""
    moved = 0
    while client.lmove(PROCESSING_KEY, QUEUE_KEY, "LEFT", "RIGHT") is not None:
        moved += 1
    if moved:
        log.warning("Recovered %d interrupted ingestion job(s) back to the queue", moved)
    return moved


def _mark_failed(document_id: int, error: str) -> None:
    from sqlmodel import Session

    from backend.app.database import get_engine
    from backend.app.models import Document

    try:
        with Session(get_engine()) as session:
            doc = session.get(Document, document_id)
            if doc:
                doc.status = "failed"
                doc.error_message = error[:500]
                session.add(doc)
                session.commit()
    except Exception:
        log.exception("Could not mark document %s failed", document_id)


def process_one(client, timeout: int = 5, blocking_client=None) -> bool:
    """Pop and run one job. Returns False if the queue was empty (timeout).

    The blocking pop uses ``blocking_client`` (no socket timeout) when
    given; ``client`` handles the short commands. A socket timeout during
    the pop means "queue still empty", not an error.
    """
    pop_client = blocking_client if blocking_client is not None else client
    try:
        job = pop_client.blmove(QUEUE_KEY, PROCESSING_KEY, timeout, "RIGHT", "LEFT")
    except (_RedisTimeoutError, TimeoutError):
        return False
    if job is None:
        return False
    try:
        document_id = int(job)
    except (TypeError, ValueError):
        log.error("Dropping malformed ingestion job: %r", job)
        client.lrem(PROCESSING_KEY, 1, job)
        return True
    log.info("Indexing document %s", document_id)
    try:
        ingest_document(document_id)
    except Exception as exc:  # ingest_document normally handles its own errors
        log.exception("Unexpected worker error for document %s", document_id)
        attempts = client.hincrby(ATTEMPTS_KEY, str(document_id), 1)
        if attempts < MAX_ATTEMPTS:
            log.warning("Re-queueing document %s (attempt %d/%d)",
                        document_id, attempts, MAX_ATTEMPTS)
            client.rpush(QUEUE_KEY, str(document_id))
        else:
            log.error("Document %s failed %d times; marking failed",
                      document_id, attempts)
            client.hdel(ATTEMPTS_KEY, str(document_id))
            _mark_failed(document_id, f"Worker failed after {attempts} attempts: {exc}")
    else:
        client.hdel(ATTEMPTS_KEY, str(document_id))
    finally:
        client.lrem(PROCESSING_KEY, 1, job)
        publish_bm25_reload()
    return True


def run_worker(client, max_jobs: int | None = None,
               stop_event: threading.Event | None = None,
               poll_timeout: int = 5, blocking_client=None) -> int:
    """Worker loop. Returns the number of jobs processed."""
    recover_processing(client)
    # Heartbeat thread: /ready and the Documents page use this to surface
    # "worker not running" instead of uploads silently sticking at
    # "uploaded". A thread (not loop-top) so long indexing jobs don't let
    # the heartbeat expire.
    heartbeat_stop = threading.Event()

    def _heartbeat() -> None:
        while not heartbeat_stop.is_set():
            worker_heartbeat(client)
            heartbeat_stop.wait(5)

    threading.Thread(target=_heartbeat, name="worker-heartbeat", daemon=True).start()
    processed = 0
    try:
        return _run_loop(client, max_jobs, stop_event, poll_timeout,
                         blocking_client, processed)
    finally:
        heartbeat_stop.set()


def _run_loop(client, max_jobs, stop_event, poll_timeout, blocking_client, processed) -> int:
    while stop_event is None or not stop_event.is_set():
        if max_jobs is not None and processed >= max_jobs:
            break
        try:
            if process_one(client, timeout=poll_timeout,
                           blocking_client=blocking_client):
                processed += 1
        except Exception as exc:  # Redis dropped etc.: pause and retry, don't die
            log.warning("Worker loop error (%s); retrying in 5s", exc)
            time.sleep(5)
    return processed


def main() -> int:
    settings = get_settings()
    setup_logging(settings.LOG_LEVEL, settings.LOG_JSON)
    if not settings.REDIS_URL:
        log.error("REDIS_URL is not set. The worker only runs in Redis mode; "
                  "without Redis the API indexes documents in-process.")
        return 2
    init_db()
    stop = threading.Event()

    def _handle(signum, _frame):
        log.info("Received signal %s; finishing current job then stopping", signum)
        stop.set()

    signal.signal(signal.SIGTERM, _handle)
    signal.signal(signal.SIGINT, _handle)

    log.info("Ingestion worker starting (queue=%s)", QUEUE_KEY)
    while not stop.is_set():
        client = get_redis()
        blocking_client = get_blocking_redis()
        if client is None or blocking_client is None:
            log.warning("Redis unreachable; worker waiting to retry")
            stop.wait(5)
            continue
        run_worker(client, stop_event=stop, blocking_client=blocking_client)
    log.info("Ingestion worker stopped")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
