"""Shared test fixtures: isolated data dir, fake LLM + fake embeddings, synchronous ingestion."""
import os
import shutil
import tempfile
from pathlib import Path

import pytest

_TMP = Path(tempfile.mkdtemp(prefix="rag-test-"))
# Pin EVERY Settings field: environment variables take precedence over the
# project-root .env in pydantic-settings, so this keeps the suite hermetic
# even when a real .env exists (e.g. REDIS_URL set on a dev machine made
# bare `pytest` fail the unconfigured-Redis tests).
os.environ.update({
    "APP_NAME": "Enterprise RAG",
    "ENVIRONMENT": "test",
    "LOG_LEVEL": "INFO",
    "LOG_JSON": "false",
    "SECRET_KEY": "test-secret-key-that-is-long-enough-1234567890",
    "ACCESS_TOKEN_EXPIRE_MINUTES": "60",
    "JWT_ALGORITHM": "HS256",
    "ALLOW_REGISTRATION": "true",
    "PUBLIC_DEMO": "false",
    "DEMO_SHUTDOWN": "false",
    "ALERT_WEBHOOK_URL": "",
    "ADMIN_EMAIL": "admin@example.com",
    "ADMIN_PASSWORD": "AdminPass123!",
    "CORS_ORIGINS": "http://localhost:5173",
    "GOOGLE_CLIENT_ID": "",
    "GOOGLE_CLIENT_SECRET": "",
    "GOOGLE_REDIRECT_URI": "",
    "RATE_LIMIT_PER_MINUTE": "1000",
    "CHAT_RATE_LIMIT_PER_MINUTE": "1000",
    "AUTH_RATE_LIMIT_PER_MINUTE": "1000",
    "DATA_DIR": str(_TMP / "data"),
    "DATABASE_URL": "",
    "MAX_UPLOAD_MB": "20",
    "MAX_DOCUMENTS_PER_USER": "50",
    "OCR_ENABLED": "true",
    "OCR_MAX_PAGES": "50",
    "OCR_LANGUAGE": "eng",
    "OCR_DPI": "200",
    "OCR_TESSERACT_PATH": "",
    "REDIS_URL": "",
    "EMBEDDING_CACHE_TTL_SECONDS": "86400",
    "LLM_PROVIDER": "fake",
    "OLLAMA_BASE_URL": "http://localhost:11434",
    "OLLAMA_MODEL": "qwen3:8b",
    "OPENAI_BASE_URL": "https://api.openai.com/v1",
    "OPENAI_API_KEY": "",
    "OPENAI_MODEL": "gpt-4o-mini",
    "LLM_TEMPERATURE": "0.1",
    "LLM_TIMEOUT_SECONDS": "120",
    "LOCAL_LLM_BASE_URL": "",
    "LOCAL_LLM_MODEL": "qwen3:8b",
    "LOCAL_LLM_API_KEY": "",
    "LOCAL_LLM_TIMEOUT_SECONDS": "3",
    "EMBEDDING_PROVIDER": "fake",
    "EMBEDDING_MODEL": "all-MiniLM-L6-v2",
    "OPENAI_EMBEDDING_MODEL": "text-embedding-3-small",
    "EMBED_BATCH_SIZE": "16",
    "INGESTION_WORKERS": "1",
    "CHUNK_SIZE": "1000",
    "CHUNK_OVERLAP": "150",
    "TOP_K_VECTOR": "20",
    "TOP_K_KEYWORD": "20",
    "TOP_K_FINAL": "5",
    "RRF_K": "60",
    "RERANKER": "embedding",
    "CROSS_ENCODER_MODEL": "cross-encoder/ms-marco-MiniLM-L-6-v2",
    "QUERY_REWRITE": "true",
    "HISTORY_TURNS": "6",
    "EVAL_ENABLED": "true",
    "SELF_CORRECTION": "true",
    "FAITHFULNESS_THRESHOLD": "0.6",
    "MAX_RETRIES": "1",
    "FRONTEND_DIST": str(_TMP / "no-frontend"),
})

from fastapi.testclient import TestClient  # noqa: E402

from backend.app.ratelimit import limiter  # noqa: E402
from backend.app.services import ingestion  # noqa: E402


@pytest.fixture(scope="session")
def client():
    # Run ingestion inline so tests don't need to poll.
    ingestion.original_schedule_ingestion = ingestion.schedule_ingestion
    ingestion.schedule_ingestion = lambda doc_id, sync=False: ingestion.ingest_document(doc_id)
    import backend.app.api.documents as docs_api

    docs_api.schedule_ingestion = ingestion.schedule_ingestion
    from backend.app.main import app

    with TestClient(app) as c:
        yield c
    shutil.rmtree(_TMP, ignore_errors=True)


@pytest.fixture(autouse=True)
def _reset_limits():
    limiter.reset()
    yield


def login(client, email="admin@example.com", password="AdminPass123!") -> dict:
    r = client.post("/api/auth/login/json", json={"email": email, "password": password})
    assert r.status_code == 200, r.text
    return {"Authorization": f"Bearer {r.json()['access_token']}"}


@pytest.fixture
def admin_headers(client):
    return login(client)
