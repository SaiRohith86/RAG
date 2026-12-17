"""Rate limiter: Redis-backed when REDIS_URL is set, in-memory otherwise.

The Redis mode uses a fixed window (INCR + EXPIRE per key per minute) so
limits are shared and correct across several app instances. The in-memory
mode is a sliding window, fine for a single instance. If Redis is
configured but unreachable, checks fall back to the in-memory limiter.
"""
import logging
import threading
import time
from collections import defaultdict, deque

from fastapi import HTTPException, Request, status

from backend.app.services.redis_client import get_redis

log = logging.getLogger(__name__)


class RateLimiter:
    def __init__(self) -> None:
        self._hits: dict[str, deque] = defaultdict(deque)
        self._lock = threading.Lock()

    def check(self, key: str, limit: int, window: float = 60.0) -> None:
        if limit <= 0:
            return
        client = get_redis()
        if client is not None and self._check_redis(client, key, limit, window):
            return
        now = time.monotonic()
        with self._lock:
            q = self._hits[key]
            while q and now - q[0] > window:
                q.popleft()
            if len(q) >= limit:
                retry = int(window - (now - q[0])) + 1
                raise HTTPException(
                    status_code=status.HTTP_429_TOO_MANY_REQUESTS,
                    detail="Rate limit exceeded. Please slow down.",
                    headers={"Retry-After": str(retry)},
                )
            q.append(now)

    def _check_redis(self, client, key: str, limit: int, window: float) -> bool:
        """Fixed-window check in Redis. True = handled, False = fall back."""
        bucket = int(time.time() // window)
        redis_key = f"rag:rl:{key}:{bucket}"
        try:
            count = client.incr(redis_key)
            if count == 1:
                client.expire(redis_key, int(window) + 1)
            if count > limit:
                retry = client.ttl(redis_key)
                raise HTTPException(
                    status_code=status.HTTP_429_TOO_MANY_REQUESTS,
                    detail="Rate limit exceeded. Please slow down.",
                    headers={"Retry-After": str(retry if retry and retry > 0 else int(window))},
                )
            return True
        except HTTPException:
            raise
        except Exception as exc:
            log.warning("Redis rate-limit check failed (%s); using in-memory limiter", exc)
            return False

    def reset(self) -> None:
        with self._lock:
            self._hits.clear()
        client = get_redis()
        if client is not None:
            try:
                for k in client.scan_iter(match="rag:rl:*"):
                    client.delete(k)
            except Exception:
                pass


limiter = RateLimiter()


def client_key(request: Request) -> str:
    """Rate-limit identity for unauthenticated requests.

    Behind one platform proxy (Render etc.) X-Forwarded-For is
    "<client-supplied entries...>, <real client as seen by the proxy>".
    The FIRST entry is attacker-controlled — rotating it would reset the
    limit on every request — so only the LAST hop (appended by the
    platform, not spoofable) is trusted. Direct connections have no
    header and fall back to the socket peer.
    """
    fwd = request.headers.get("x-forwarded-for")
    if fwd:
        hops = [h.strip() for h in fwd.split(",") if h.strip()]
        if hops:
            return hops[-1]
    return request.client.host if request.client else "unknown"
