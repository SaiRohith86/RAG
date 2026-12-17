"""Liveness (/health) and readiness (/ready) probes."""
from fastapi import APIRouter
from fastapi.responses import JSONResponse
from sqlalchemy import text
from sqlmodel import Session

from backend.app.config import get_settings
from backend.app.database import get_engine
from backend.app.services import warmup
from backend.app.services.llm import get_llm
from backend.app.services.redis_client import redis_status, worker_status
from backend.app.services.vector_store import get_vector_store

router = APIRouter(tags=["health"])


@router.get("/health")
def health():
    s = get_settings()
    return {"status": "ok", "service": s.APP_NAME, "version": "1.0.0"}


@router.get("/ready")
def ready():
    s = get_settings()
    checks = {}

    try:
        with Session(get_engine()) as session:
            session.exec(text("SELECT 1"))
        checks["database"] = {"ok": True, "detail": "connected"}
    except Exception as exc:
        checks["database"] = {"ok": False, "detail": str(exc)[:200]}

    try:
        n = get_vector_store().count()
        checks["vector_store"] = {"ok": True, "detail": f"{n} chunks"}
    except Exception as exc:
        checks["vector_store"] = {"ok": False, "detail": str(exc)[:200]}

    llm = get_llm()
    ok, detail = llm.health()
    checks["llm"] = {"ok": ok, "detail": detail, "provider": llm.name, "model": llm.model}

    # Hybrid local-first LLM: reported for visibility only. The laptop
    # being off must never fail readiness — cloud fallback serves chat.
    if hasattr(llm, "local_status"):
        checks["local_llm"] = llm.local_status()
    else:
        checks["local_llm"] = {"ok": True, "configured": False,
                               "detail": "not configured (cloud/local provider only)"}

    emb_ok, emb_detail = warmup.embedding_status()
    checks["embeddings"] = {"ok": emb_ok, "detail": emb_detail, "provider": s.EMBEDDING_PROVIDER}

    # Redis is optional: configured-but-down is reported as degraded and
    # does not fail readiness (the app falls back to in-process mode).
    checks["redis"] = redis_status()

    # Worker missing in Redis mode = uploads queue forever. Degraded, not
    # a hard readiness failure: chat over already-indexed docs still works.
    checks["worker"] = worker_status()

    all_ok = all(c["ok"] for name, c in checks.items() if name not in ("redis", "worker", "local_llm"))
    return JSONResponse(status_code=200 if all_ok else 503,
                        content={"status": "ready" if all_ok else "not_ready", "checks": checks})
