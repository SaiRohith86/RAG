"""Owner alerts for demo quota/shutdown events.

No SMTP in this app, so "tell the owner" means, in order:
1. a structured log warning (visible in the host's log stream, e.g. Render),
2. an audit-log entry (admin Audit tab, action ``quota_exceeded`` /
   ``demo_shutdown``),
3. optionally, a POST to ALERT_WEBHOOK_URL (any webhook receiver the owner
   controls, e.g. a chat-bot webhook) with a small JSON payload.

Throttled in-process to once per hour per event, so 150 users hitting the
limit produce one alert, not 150. Alerting never breaks the request that
triggered it, and the payload never contains API keys or provider bodies.
"""
import logging
import threading
import time
from datetime import datetime, timezone
from typing import Dict

import httpx

from backend.app.config import get_settings
from backend.app.services.audit import record_audit

log = logging.getLogger(__name__)

THROTTLE_SECONDS = 3600
_last_sent: Dict[str, float] = {}
_lock = threading.Lock()


def _send_webhook(url: str, event: str, details: str) -> None:
    try:
        httpx.post(url, timeout=5, json={
            "event": event,
            "message": f"Enterprise RAG demo alert: {event}. {details}",
            "details": details,
            "timestamp": datetime.now(timezone.utc).isoformat(),
        })
    except Exception as exc:  # webhook is best-effort only
        log.warning("Alert webhook failed for %s: %s", event, exc)


def notify_owner(event: str, details: str = "") -> bool:
    """Alert the owner about `event`, at most once per hour per event.

    Returns True if an alert was emitted, False if throttled.
    """
    now = time.monotonic()
    with _lock:
        if now - _last_sent.get(event, -THROTTLE_SECONDS) < THROTTLE_SECONDS:
            return False
        _last_sent[event] = now
    log.warning("OWNER ALERT %s: %s", event, details)
    # record_audit uses its own session; the session argument is unused.
    record_audit(None, None, event, "demo", "", details)  # type: ignore[arg-type]
    url = get_settings().ALERT_WEBHOOK_URL.strip()
    if url:
        threading.Thread(target=_send_webhook, args=(url, event, details),
                         daemon=True, name="alert-webhook").start()
    return True


def _reset_throttle_for_tests() -> None:
    with _lock:
        _last_sent.clear()
