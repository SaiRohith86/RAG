"""Enterprise RAG - FastAPI application entry point.

Run (from the repository root):  uvicorn backend.app.main:app --reload
"""
import logging
from contextlib import asynccontextmanager
from pathlib import Path

from fastapi import FastAPI, Request
from fastapi.exceptions import RequestValidationError
from fastapi.middleware.cors import CORSMiddleware
from fastapi.middleware.gzip import GZipMiddleware
from fastapi.responses import FileResponse, JSONResponse
from fastapi.staticfiles import StaticFiles
from sqlmodel import Session

from backend.app.api import admin, auth, chat, documents, health
from backend.app.config import get_settings
from backend.app.database import get_engine, init_db
from backend.app.logging_setup import RequestContextMiddleware, request_id_var, setup_logging
from backend.app.services import warmup
from backend.app.services.embeddings import ProviderError
from backend.app.services.keyword_search import bm25_service
from backend.app.services.redis_client import redis_configured, start_bm25_subscriber

settings = get_settings()
setup_logging(settings.LOG_LEVEL, settings.LOG_JSON)
logger = logging.getLogger("enterprise_rag")


@asynccontextmanager
async def lifespan(app: FastAPI):
    problems = settings.production_problems()
    if problems:
        for p in problems:
            logger.error("Configuration problem: %s", p)
        raise RuntimeError("Refusing to start in production with insecure configuration: " + "; ".join(problems))
    if settings.SECRET_KEY == "change-me-in-production":
        logger.warning("Using the default SECRET_KEY - fine for local dev, NOT for production")

    logger.info("Starting %s (%s)", settings.APP_NAME, settings.ENVIRONMENT)
    init_db()
    if settings.DEMO_SHUTDOWN:
        # Flipping the kill switch restarts the service; alert the owner so
        # the shutdown is visible in logs / Audit tab / webhook at once.
        from backend.app.services.alerts import notify_owner

        notify_owner("demo_shutdown", "Service started with DEMO_SHUTDOWN=true; "
                                      "chat and registration are shut down.")
    with Session(get_engine()) as session:
        auth.bootstrap_admin(session)
        _recover_interrupted(session)
        bm25_service.reload_index(session)
    if redis_configured():
        # The worker indexes documents in another process; reload the
        # in-memory BM25 index and refresh the Chroma handle (its cached
        # HNSW segment reader goes stale when the worker writes) whenever
        # it publishes a change.
        def _reload_bm25() -> None:
            from backend.app.services.vector_store import refresh_vector_store

            refresh_vector_store()
            with Session(get_engine()) as session:
                bm25_service.reload_index(session)

        start_bm25_subscriber(_reload_bm25)
    warmup.start()
    yield
    logger.info("Shutting down")


def _recover_interrupted(session: Session) -> None:
    """Documents stuck mid-ingestion (e.g. after a crash/restart) are re-queued."""
    from sqlmodel import select

    from backend.app.models import Document
    from backend.app.services.ingestion import schedule_ingestion

    pending = ["uploaded", "parsing", "ocr", "chunking", "indexing"]
    stuck = session.exec(select(Document).where(Document.status.in_(pending))).all()
    for d in stuck:
        logger.info("Re-queueing interrupted ingestion for document %s", d.id)
        schedule_ingestion(d.id)


app = FastAPI(
    title="Enterprise RAG API",
    description="Retrieval-augmented question answering over company documents: hybrid search (vector + BM25 "
                "with reciprocal rank fusion), reranking, history-aware query rewriting, cited answers, "
                "evaluation and self-correction.",
    version="1.0.0",
    lifespan=lifespan,
    docs_url="/api/docs",
    redoc_url=None,
    openapi_url="/api/openapi.json",
)

app.add_middleware(GZipMiddleware, minimum_size=1024)
app.add_middleware(
    CORSMiddleware,
    allow_origins=settings.cors_origins,
    allow_credentials=True,
    allow_methods=["GET", "POST", "PATCH", "DELETE", "OPTIONS"],
    allow_headers=["Authorization", "Content-Type", "X-Request-ID"],
)
app.add_middleware(RequestContextMiddleware)


@app.middleware("http")
async def security_headers(request: Request, call_next):
    response = await call_next(request)
    response.headers.setdefault("X-Content-Type-Options", "nosniff")
    response.headers.setdefault("X-Frame-Options", "DENY")
    response.headers.setdefault("Referrer-Policy", "strict-origin-when-cross-origin")
    return response


@app.exception_handler(ProviderError)
async def provider_error_handler(request: Request, exc: ProviderError):
    return JSONResponse(status_code=503, content={"detail": str(exc), "request_id": request_id_var.get()})


@app.exception_handler(RequestValidationError)
async def validation_error_handler(request: Request, exc: RequestValidationError):
    errors = [{"field": ".".join(str(p) for p in e["loc"][1:]), "message": e["msg"]} for e in exc.errors()]
    return JSONResponse(status_code=422, content={"detail": "Validation failed", "errors": errors})


@app.exception_handler(Exception)
async def unhandled_error_handler(request: Request, exc: Exception):
    logger.exception("Unhandled error")
    return JSONResponse(status_code=500,
                        content={"detail": "Internal server error", "request_id": request_id_var.get()})


app.include_router(health.router)
for r in (auth.router, documents.router, chat.router, admin.router):
    app.include_router(r, prefix="/api")


# ---- Serve the built React app (single container in production) ----
dist: Path = settings.FRONTEND_DIST
if (dist / "index.html").exists():
    if (dist / "assets").exists():
        app.mount("/assets", StaticFiles(directory=dist / "assets"), name="assets")

    @app.get("/{full_path:path}", include_in_schema=False)
    def spa(full_path: str):
        if full_path.startswith("api/"):
            return JSONResponse(status_code=404, content={"detail": "Not found"})
        candidate = (dist / full_path).resolve()
        if full_path and candidate.is_file() and dist.resolve() in candidate.parents:
            return FileResponse(candidate)
        return FileResponse(dist / "index.html")
else:
    @app.get("/", include_in_schema=False)
    def root():
        return {"service": settings.APP_NAME, "docs": "/api/docs",
                "note": "Frontend not built. Run `npm run build` in frontend/ or use the Vite dev server."}
