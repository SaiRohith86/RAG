"""Optional Redis integration.

Redis is an *optional* scaling layer. When ``REDIS_URL`` is empty (the
default) every helper here returns ``None`` and the app behaves exactly as
the single-process version: in-process ingestion thread pool, in-memory
rate limiter, no embedding cache.

When ``REDIS_URL`` is set, Redis provides:
- the ingestion job queue (see ``backend.app.worker``),
- a shared rate-limit store (correct across app instances),
- an embedding cache,
- a pub/sub channel so the app reloads its BM25 index after the worker
  indexes a document.

If ``REDIS_URL`` is set but Redis is unreachable, we log a clear warning
and fall back to the in-process behaviour instead of crashing; ``/ready``
reports Redis as degraded. Availability is re-checked at most every few
seconds so a dead Redis does not add a connect timeout to every request.
"""
import logging
import threading
import time
from typing import Callable

from backend.app.config import get_settings

log = logging.getLogger(__name__)

BM25_RELOAD_CHANNEL = "rag:bm25:reload"
WORKER_HEARTBEAT_KEY = "rag:worker:heartbeat"
WORKER_HEARTBEAT_TTL_SECONDS = 20

_RECHECK_SECONDS = 5.0

_lock = threading.Lock()
_client = None            # redis.Redis instance (created lazily)
_blocking_client = None   # dedicated client for blocking commands (worker)
_available = False        # result of the last ping
_last_check = 0.0         # monotonic time of the last ping
_warned = False           # warn once per outage, not per request
_override = None          # test hook: injected client (e.g. fakeredis)
_override_set = False

_subscriber_started = False


def set_redis_client(client) -> None:
    """Inject a Redis client (tests use fakeredis). Pass None to clear."""
    global _override, _override_set
    with _lock:
        _override = client
        _override_set = client is not None


def reset_redis_state() -> None:
    """Forget the cached client/availability (used by tests)."""
    global _client, _blocking_client, _available, _last_check, _warned
    global _override, _override_set
    with _lock:
        _client = None
        _blocking_client = None
        _available = False
        _last_check = 0.0
        _warned = False
        _override = None
        _override_set = False


def redis_configured() -> bool:
    return bool(get_settings().REDIS_URL) or _override_set


def _new_client(url: str, socket_timeout: float | None = 5):
    import redis

    return redis.Redis.from_url(
        url,
        decode_responses=True,
        socket_connect_timeout=2,
        socket_timeout=socket_timeout,
        health_check_interval=30,
    )


def get_redis():
    """Return a reachable Redis client, or None (not configured / unreachable)."""
    global _client, _available, _last_check, _warned
    if _override_set:
        return _override
    url = get_settings().REDIS_URL
    if not url:
        return None
    now = time.monotonic()
    with _lock:
        if _client is not None and now - _last_check < _RECHECK_SECONDS:
            return _client if _available else None
        if _client is None:
            try:
                _client = _new_client(url)
            except Exception as exc:  # malformed URL etc.
                if not _warned:
                    log.warning("REDIS_URL is set but invalid (%s); "
                                "falling back to in-process mode", exc)
                    _warned = True
                _last_check = now
                _available = False
                return None
        _last_check = now
        try:
            _client.ping()
        except Exception as exc:
            if not _warned:
                log.warning("Redis unreachable at REDIS_URL (%s); falling back to "
                            "in-process ingestion/rate-limiting until it returns", exc)
                _warned = True
            _available = False
            return None
        if _warned:
            log.info("Redis is reachable again; resuming Redis-backed mode")
            _warned = False
        _available = True
        return _client


def get_blocking_redis():
    """Client for blocking commands (the worker's BLMOVE queue pop).

    The shared client has a short socket_timeout so normal commands fail
    fast, but that timeout also fires while a blocking pop is legitimately
    waiting on an empty queue, raising "Timeout reading from ..." instead
    of returning None. This dedicated client therefore has no socket
    timeout; the blocking command's own timeout bounds the wait. Normal
    commands should keep using get_redis().
    """
    global _blocking_client
    if _override_set:
        return _override
    if get_redis() is None:  # not configured / unreachable (also logs once)
        return None
    with _lock:
        if _blocking_client is None:
            _blocking_client = _new_client(
                get_settings().REDIS_URL, socket_timeout=None)
        return _blocking_client


def redis_status() -> dict:
    """Status dict for /ready. Never raises.

    Not configured -> ok (in-process mode is a supported setup).
    Configured but unreachable -> ok=False + degraded=True; the app still
    serves traffic, so this must not fail the readiness probe.
    """
    if not redis_configured():
        return {"ok": True, "configured": False,
                "detail": "not configured (in-process mode)"}
    client = get_redis()
    if client is None:
        return {"ok": False, "configured": True, "degraded": True,
                "detail": "configured but unreachable; running in-process fallback"}
    try:
        client.ping()
        return {"ok": True, "configured": True, "detail": "connected"}
    except Exception as exc:
        return {"ok": False, "configured": True, "degraded": True,
                "detail": f"unreachable: {exc}"[:200]}


def worker_heartbeat(client=None) -> bool:
    """Refresh the worker liveness key (called by the worker loop).

    Without this, a dead/absent worker is invisible: uploads queue in
    Redis and sit at "uploaded" forever with no error anywhere.
    """
    client = client if client is not None else get_redis()
    if client is None:
        return False
    try:
        client.set(WORKER_HEARTBEAT_KEY, str(int(time.time())),
                   ex=WORKER_HEARTBEAT_TTL_SECONDS)
        return True
    except Exception as exc:
        log.warning("Worker heartbeat failed (%s)", exc)
        return False


def worker_status() -> dict:
    """Worker liveness for /ready. Never raises, never hard-fails.

    Not configured (no Redis) -> ok, ingestion is in-process.
    Redis mode but no heartbeat -> degraded: uploads will queue until
    `python -m backend.app.worker` is running.
    """
    if not redis_configured():
        return {"ok": True, "configured": False,
                "detail": "not needed (in-process ingestion)"}
    client = get_redis()
    if client is None:
        return {"ok": False, "configured": True, "degraded": True,
                "detail": "Redis unreachable; worker state unknown"}
    try:
        beat = client.get(WORKER_HEARTBEAT_KEY)
    except Exception as exc:
        return {"ok": False, "configured": True, "degraded": True,
                "detail": f"heartbeat check failed: {exc}"[:200]}
    if beat is None:
        return {"ok": False, "configured": True, "degraded": True,
                "detail": "worker not running; uploads will stay queued "
                          "(start: python -m backend.app.worker)"}
    return {"ok": True, "configured": True, "detail": "worker heartbeat present"}


def publish_bm25_reload() -> None:
    """Tell app processes to reload their BM25 index (worker indexed a doc)."""
    client = get_redis()
    if client is None:
        return
    try:
        client.publish(BM25_RELOAD_CHANNEL, "reload")
    except Exception as exc:
        log.warning("Could not publish BM25 reload: %s", exc)


def start_bm25_subscriber(reload_callback: Callable[[], None]) -> None:
    """Background thread: reload BM25 whenever the worker publishes.

    No-op when Redis is not configured. Reconnects with a pause if the
    connection drops. Started once per process.
    """
    global _subscriber_started
    if not redis_configured():
        return
    with _lock:
        if _subscriber_started:
            return
        _subscriber_started = True

    def _run() -> None:
        while True:
            client = get_redis()
            if client is None:
                time.sleep(_RECHECK_SECONDS)
                continue
            pubsub = None
            try:
                pubsub = client.pubsub(ignore_subscribe_messages=True)
                pubsub.subscribe(BM25_RELOAD_CHANNEL)
                log.info("Listening for BM25 reload messages on Redis")
                for _message in pubsub.listen():
                    try:
                        reload_callback()
                    except Exception:
                        log.exception("BM25 reload after Redis message failed")
            except Exception as exc:
                log.warning("BM25 reload subscriber disconnected (%s); retrying", exc)
                time.sleep(_RECHECK_SECONDS)
            finally:
                if pubsub is not None:
                    try:
                        pubsub.close()
                    except Exception:
                        pass

    threading.Thread(target=_run, name="bm25-subscriber", daemon=True).start()
