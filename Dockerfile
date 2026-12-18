# ---------- Stage 1: build the React frontend ----------
FROM node:22-alpine AS frontend
WORKDIR /frontend
COPY frontend/package.json frontend/package-lock.json ./
RUN npm ci --no-audit --no-fund
COPY frontend/ ./
RUN npm run build

# ---------- Stage 2: Python API + built frontend ----------
FROM python:3.12-slim AS runtime

ENV PYTHONDONTWRITEBYTECODE=1 \
    PYTHONUNBUFFERED=1 \
    PIP_NO_CACHE_DIR=1 \
    PIP_DISABLE_PIP_VERSION_CHECK=1 \
    HOME=/home/app \
    DATA_DIR=/app/data \
    FRONTEND_DIST=/app/frontend/dist \
    PORT=8000

RUN groupadd --system app && useradd --system --gid app --create-home --home-dir /home/app app
WORKDIR /app

# Tesseract OCR engine (+ English data) for scanned-PDF uploads.
# System binary, not a pip package; --no-install-recommends keeps it lean.
RUN apt-get update \
 && apt-get install -y --no-install-recommends tesseract-ocr tesseract-ocr-eng \
 && rm -rf /var/lib/apt/lists/*

COPY backend/requirements.txt backend/requirements.txt
RUN pip install -r backend/requirements.txt

COPY backend/ backend/
COPY alembic.ini alembic.ini
COPY scripts/ scripts/
COPY sample_docs/ sample_docs/
COPY --from=frontend /frontend/dist frontend/dist

# Bake the local embedding model (~80 MB) into the image so containers start without downloading it.
ARG PRELOAD_EMBEDDINGS=true
RUN if [ "$PRELOAD_EMBEDDINGS" = "true" ]; then \
      python -c "from chromadb.utils.embedding_functions import DefaultEmbeddingFunction as D; D()(['warm up'])"; \
    fi

RUN mkdir -p /app/data && chown -R app:app /app /home/app
USER app

EXPOSE 8000
VOLUME ["/app/data"]

HEALTHCHECK --interval=30s --timeout=5s --start-period=40s --retries=3 \
  CMD python -c "import os,urllib.request; urllib.request.urlopen(f'http://127.0.0.1:{os.environ.get(\"PORT\",\"8000\")}/health', timeout=4)" || exit 1

# One uvicorn worker on purpose: the BM25 index lives in memory.
# Optional Redis (REDIS_URL) moves ingestion to a separate worker process
# (python -m backend.app.worker) and shares rate limits + embedding cache.
# No --forwarded-allow-ips='*': trusting X-Forwarded-For from anyone lets
# clients spoof their IP and evade rate limits. ratelimit.client_key reads
# only the last XFF hop (appended by the platform proxy) instead.
CMD ["sh", "-c", "uvicorn backend.app.main:app --host 0.0.0.0 --port ${PORT} --workers 1"]
