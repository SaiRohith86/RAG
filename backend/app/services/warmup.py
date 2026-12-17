"""Load the embedding model in the background at startup so the first request isn't slow."""
import logging
import threading
from typing import Tuple

from backend.app.services.embeddings import get_embedding_provider

log = logging.getLogger(__name__)

_state = {"status": "pending", "detail": "embedding model loading"}


def _run() -> None:
    try:
        get_embedding_provider().embed_query("warm up")
        _state.update(status="ok", detail="embedding model loaded")
    except Exception as exc:
        log.error("Embedding warm-up failed: %s", exc)
        _state.update(status="error", detail=str(exc)[:300])


def start(sync: bool = False) -> None:
    if sync:
        _run()
    else:
        threading.Thread(target=_run, daemon=True, name="embed-warmup").start()


def embedding_status() -> Tuple[bool, str]:
    if _state["status"] == "error":
        # allow recovery (e.g. network came back) on the next probe
        start()
    return _state["status"] == "ok", _state["detail"]
