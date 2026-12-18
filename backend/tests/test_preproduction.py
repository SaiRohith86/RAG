"""Pre-production basics: upload batch atomicity, auth rate limiting /
XFF spoof resistance, worker heartbeat, ingestion dedupe."""
import threading
import time
import uuid
from types import SimpleNamespace

import fakeredis
import pytest

from backend.app.config import get_settings
from backend.app.ratelimit import client_key
from backend.app.services import ingestion, redis_client
from backend.app.services.redis_client import (
    reset_redis_state,
    set_redis_client,
    worker_heartbeat,
    worker_status,
)


@pytest.fixture
def fake_redis():
    client = fakeredis.FakeRedis(decode_responses=True)
    set_redis_client(client)
    yield client
    reset_redis_state()


# ---- #2 multi-file upload: bad file must not strand earlier docs -------

def test_upload_batch_validates_all_before_creating(client, admin_headers):
    marker = uuid.uuid4().hex
    good = (f"good-{marker}.txt", f"unique content {marker}".encode(), "text/plain")
    bad = ("evil.exe", b"MZ....", "application/octet-stream")
    r = client.post("/api/documents", headers=admin_headers,
                    files=[("files", good), ("files", bad)])
    assert r.status_code == 415, r.text
    docs = client.get("/api/documents", headers=admin_headers).json()
    assert not any(d["filename"] == good[0] for d in docs), \
        "earlier file was created despite batch failure (stranded upload)"


def test_upload_batch_duplicate_within_batch_rejected(client, admin_headers):
    marker = uuid.uuid4().hex
    data = f"same content {marker}".encode()
    r = client.post("/api/documents", headers=admin_headers,
                    files=[("files", (f"a-{marker}.txt", data, "text/plain")),
                           ("files", (f"b-{marker}.txt", data, "text/plain"))])
    assert r.status_code == 409, r.text
    docs = client.get("/api/documents", headers=admin_headers).json()
    assert not any(marker in d["filename"] for d in docs)


# ---- #3 XFF spoof resistance + strict auth limit ------------------------

def _request(xff=None, host="10.0.0.1"):
    headers = {"x-forwarded-for": xff} if xff else {}
    return SimpleNamespace(headers=headers, client=SimpleNamespace(host=host))


def test_client_key_uses_last_xff_hop_only():
    # Attacker rotates the first entry; identity must not change.
    assert client_key(_request("1.1.1.1, 203.0.113.9")) == "203.0.113.9"
    assert client_key(_request("2.2.2.2, 203.0.113.9")) == "203.0.113.9"
    assert client_key(_request("203.0.113.9")) == "203.0.113.9"
    assert client_key(_request(None)) == "10.0.0.1"
    assert client_key(_request(" , ")) == "10.0.0.1"


def test_login_rate_limited_strictly(client, monkeypatch):
    monkeypatch.setattr(get_settings(), "AUTH_RATE_LIMIT_PER_MINUTE", 3)
    codes = []
    for i in range(5):
        r = client.post("/api/auth/login/json",
                        json={"email": "nobody@example.com", "password": "wrong-password"},
                        headers={"X-Forwarded-For": f"9.9.9.{i}, 203.0.113.9"})
        codes.append(r.status_code)
    # Spoofed first hops don't reset the bucket: 401s then 429.
    assert codes[:3] == [401, 401, 401], codes
    assert codes[3] == 429 and codes[4] == 429, codes


# ---- #1 worker heartbeat / ready ----------------------------------------

def test_worker_status_without_redis_is_ok():
    reset_redis_state()
    status = worker_status()
    assert status["ok"] is True and status["configured"] is False


def test_worker_status_missing_heartbeat_is_degraded(fake_redis):
    status = worker_status()
    assert status["ok"] is False and status["degraded"] is True
    assert "worker not running" in status["detail"]
    assert worker_heartbeat(fake_redis) is True
    assert fake_redis.ttl(redis_client.WORKER_HEARTBEAT_KEY) > 0
    status = worker_status()
    assert status["ok"] is True


def test_run_worker_writes_heartbeat(fake_redis):
    from backend.app import worker

    assert worker.run_worker(fake_redis, max_jobs=0, poll_timeout=1) == 0
    # Heartbeat thread fires immediately; give it a moment.
    for _ in range(50):
        if fake_redis.get(redis_client.WORKER_HEARTBEAT_KEY):
            break
        time.sleep(0.05)
    assert fake_redis.get(redis_client.WORKER_HEARTBEAT_KEY) is not None


def test_ready_reports_worker_degraded_not_failure(client, fake_redis):
    r = client.get("/ready")
    checks = r.json()["checks"]
    assert checks["worker"]["ok"] is False
    assert checks["worker"]["degraded"] is True
    # Degraded worker must not flip overall readiness by itself: status
    # reflects only hard checks (fake LLM/embeddings in tests are ok).
    assert r.status_code == 200, r.text


# ---- #4 ingestion dedupe -------------------------------------------------

def test_ingestion_claim_is_exclusive():
    assert ingestion._claim_ingestion(987654) is True
    assert ingestion._claim_ingestion(987654) is False
    ingestion._release_ingestion(987654)
    assert ingestion._claim_ingestion(987654) is True
    ingestion._release_ingestion(987654)


def test_concurrent_ingest_same_document_runs_once(client, admin_headers, monkeypatch):
    marker = uuid.uuid4().hex
    r = client.post("/api/documents", headers=admin_headers,
                    files=[("files", (f"dedupe-{marker}.txt",
                                      f"dedupe content {marker} ".encode() * 20,
                                      "text/plain"))])
    assert r.status_code == 202, r.text
    doc_id = r.json()[0]["id"]

    started = threading.Event()
    release = threading.Event()
    calls = []
    real_parse = ingestion.parse_file

    def slow_parse(path, **kwargs):
        calls.append(path)
        started.set()
        release.wait(timeout=10)
        return real_parse(path, **kwargs)

    monkeypatch.setattr(ingestion, "parse_file", slow_parse)
    first = threading.Thread(target=ingestion.ingest_document, args=(doc_id,))
    first.start()
    assert started.wait(timeout=10)
    # Second concurrent ingest must return immediately without parsing.
    t0 = time.monotonic()
    ingestion.ingest_document(doc_id)
    assert time.monotonic() - t0 < 2
    assert len(calls) == 1
    release.set()
    first.join(timeout=30)
    assert not first.is_alive()
    docs = client.get("/api/documents", headers=admin_headers).json()
    doc = next(d for d in docs if d["id"] == doc_id)
    assert doc["status"] == "indexed" and doc["chunk_count"] > 0
