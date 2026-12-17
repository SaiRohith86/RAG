"""Redis layer tests, using fakeredis (no real Redis server needed).

Covers: queue enqueue + dedupe, worker processing, crash recovery from the
processing list, retry-then-fail, shared rate limiting, embedding cache
hit/miss, and graceful fallback when Redis is configured but unreachable.
"""
import hashlib
import uuid
from types import SimpleNamespace

import fakeredis
import pytest
from fastapi import HTTPException
from sqlmodel import Session

from backend.app import worker
from backend.app.config import get_settings
from backend.app.database import get_engine
from backend.app.models import Document
from backend.app.ratelimit import RateLimiter, limiter
from backend.app.services import ingestion, redis_client
from backend.app.services.embeddings import CachedEmbeddings, FakeEmbeddings
from backend.app.services.redis_client import (
    get_redis,
    redis_status,
    reset_redis_state,
    set_redis_client,
)


@pytest.fixture
def fake_redis():
    client = fakeredis.FakeRedis(decode_responses=True)
    set_redis_client(client)
    yield client
    reset_redis_state()
    limiter.reset()


@pytest.fixture(autouse=True)
def _clean_redis_state():
    reset_redis_state()
    yield
    reset_redis_state()


def _make_document(text: str) -> int:
    s = get_settings()
    s.ensure_dirs()
    stored = s.upload_dir / f"{uuid.uuid4().hex}.txt"
    stored.write_text(text, encoding="utf-8")
    with Session(get_engine()) as session:
        doc = Document(filename="redis-test.txt", file_size=len(text),
                       content_hash=hashlib.sha256(text.encode()).hexdigest(),
                       stored_path=str(stored))
        session.add(doc)
        session.commit()
        session.refresh(doc)
        return doc.id


def _doc_status(document_id: int) -> str:
    with Session(get_engine()) as session:
        return session.get(Document, document_id).status


# ---- Queue + worker -------------------------------------------------------

def test_enqueue_and_dedupe(fake_redis):
    assert ingestion.enqueue_ingestion(42) is True
    assert ingestion.enqueue_ingestion(42) is True  # duplicate skipped
    assert fake_redis.lrange(ingestion.QUEUE_KEY, 0, -1) == ["42"]


def test_schedule_uses_queue_when_redis_available(fake_redis):
    # conftest swaps schedule_ingestion for a synchronous version; use the real one.
    schedule = getattr(ingestion, "original_schedule_ingestion", ingestion.schedule_ingestion)
    schedule(7)
    assert fake_redis.lrange(ingestion.QUEUE_KEY, 0, -1) == ["7"]


def test_worker_processes_job_end_to_end(client, fake_redis):
    doc_id = _make_document("Redis queues move indexing out of the API process. " * 5)
    assert ingestion.enqueue_ingestion(doc_id)
    processed = worker.run_worker(fake_redis, max_jobs=1, poll_timeout=1)
    assert processed == 1
    assert _doc_status(doc_id) == "indexed"
    assert fake_redis.llen(ingestion.QUEUE_KEY) == 0
    assert fake_redis.llen(ingestion.PROCESSING_KEY) == 0


def test_worker_recovers_crashed_job_from_processing(client, fake_redis):
    doc_id = _make_document("A crashed worker must not lose this job. " * 5)
    fake_redis.rpush(ingestion.PROCESSING_KEY, str(doc_id))  # died mid-job
    processed = worker.run_worker(fake_redis, max_jobs=1, poll_timeout=1)
    assert processed == 1
    assert _doc_status(doc_id) == "indexed"


def test_worker_retries_then_marks_failed(client, fake_redis, monkeypatch):
    doc_id = _make_document("This job keeps blowing up. " * 5)

    def boom(_doc_id):
        raise RuntimeError("kaboom")

    monkeypatch.setattr(worker, "ingest_document", boom)
    ingestion.enqueue_ingestion(doc_id)
    processed = worker.run_worker(fake_redis, max_jobs=worker.MAX_ATTEMPTS, poll_timeout=1)
    assert processed == worker.MAX_ATTEMPTS
    assert _doc_status(doc_id) == "failed"
    assert fake_redis.llen(ingestion.QUEUE_KEY) == 0
    assert fake_redis.llen(ingestion.PROCESSING_KEY) == 0


def test_worker_drops_malformed_job(fake_redis):
    fake_redis.rpush(ingestion.QUEUE_KEY, "not-a-document-id")
    assert worker.process_one(fake_redis, timeout=1) is True
    assert fake_redis.llen(ingestion.PROCESSING_KEY) == 0


def test_worker_idle_socket_timeout_is_not_an_error(fake_redis):
    # Regression: socket_timeout == BLMOVE timeout made idle waiting raise
    # "Timeout reading from ..." every poll instead of returning no job.
    from redis.exceptions import TimeoutError as RedisTimeoutError

    class TimingOutClient:
        def blmove(self, *args, **kwargs):
            raise RedisTimeoutError("Timeout reading from localhost:6380")

    assert worker.process_one(fake_redis, timeout=5,
                              blocking_client=TimingOutClient()) is False


def test_blocking_client_has_no_socket_timeout(fake_redis):
    # Normal commands keep the short timeout; blocking pops must not have one.
    normal = redis_client._new_client("redis://localhost:6380/0")
    blocking = redis_client._new_client("redis://localhost:6380/0",
                                        socket_timeout=None)
    assert normal.connection_pool.connection_kwargs["socket_timeout"] == 5
    assert blocking.connection_pool.connection_kwargs["socket_timeout"] is None
    # With a client injected (tests), the blocking getter returns it.
    assert redis_client.get_blocking_redis() is fake_redis


# ---- Rate limiting --------------------------------------------------------

def test_redis_rate_limiter_is_shared(fake_redis):
    first, second = RateLimiter(), RateLimiter()  # two "instances"
    first.check("user:1", limit=2)
    second.check("user:1", limit=2)
    with pytest.raises(HTTPException) as exc:
        first.check("user:1", limit=2)
    assert exc.value.status_code == 429
    assert int(exc.value.headers["Retry-After"]) > 0


def test_rate_limiter_falls_back_without_redis():
    rl = RateLimiter()
    rl.check("user:9", limit=1)
    with pytest.raises(HTTPException):
        rl.check("user:9", limit=1)


# ---- Embedding cache ------------------------------------------------------

class CountingEmbeddings(FakeEmbeddings):
    def __init__(self):
        super().__init__()
        self.calls = 0

    def embed(self, texts):
        self.calls += 1
        return super().embed(texts)


def test_embedding_cache_hit_and_miss(fake_redis):
    inner = CountingEmbeddings()
    cached = CachedEmbeddings(inner, "test-model", ttl_seconds=60)
    first = cached.embed(["hello world", "another chunk"])
    assert inner.calls == 1
    second = cached.embed(["hello world", "another chunk"])
    assert inner.calls == 1  # served from Redis
    assert first == second
    cached.embed(["hello world", "brand new text"])  # partial miss
    assert inner.calls == 2
    keys = list(fake_redis.scan_iter(match="rag:emb:*"))
    assert len(keys) == 3
    assert all(0 < fake_redis.ttl(k) <= 60 for k in keys)


def test_embedding_cache_keyed_by_model(fake_redis):
    inner = CountingEmbeddings()
    CachedEmbeddings(inner, "model-a").embed(["same text"])
    CachedEmbeddings(inner, "model-b").embed(["same text"])
    assert inner.calls == 2  # different model = different cache entry


def test_embedding_cache_no_redis_passthrough():
    inner = CountingEmbeddings()
    cached = CachedEmbeddings(inner, "test-model")
    cached.embed(["hello"])
    cached.embed(["hello"])
    assert inner.calls == 2  # no Redis configured -> no caching, still works


# ---- Graceful degradation -------------------------------------------------

def test_unreachable_redis_falls_back(monkeypatch):
    monkeypatch.setattr(
        redis_client, "get_settings",
        lambda: SimpleNamespace(REDIS_URL="redis://127.0.0.1:6399/0"))
    reset_redis_state()
    assert get_redis() is None
    status = redis_status()
    assert status["ok"] is False
    assert status["degraded"] is True
    # Enqueue reports unavailable so scheduling falls back to the thread pool,
    # and rate limiting keeps working in memory.
    assert ingestion.enqueue_ingestion(123) is False
    RateLimiter().check("user:5", limit=5)


def test_redis_status_not_configured():
    status = redis_status()
    assert status["ok"] is True
    assert status["configured"] is False


def test_ready_reports_redis(client):
    r = client.get("/ready")
    assert "redis" in r.json()["checks"]
    assert r.json()["checks"]["redis"]["configured"] is False
