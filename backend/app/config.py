"""Application settings, loaded from environment variables / .env via pydantic-settings."""
from functools import lru_cache
from pathlib import Path
from typing import List, Literal

from pydantic import field_validator
from pydantic_settings import BaseSettings, SettingsConfigDict

ROOT_DIR = Path(__file__).resolve().parents[2]


class Settings(BaseSettings):
    # Absolute path: always the project-root .env, whatever the cwd is.
    # (A relative ".env" silently fell back to defaults/SQLite when uvicorn
    # was launched from backend/ instead of the project root.)
    model_config = SettingsConfigDict(env_file=ROOT_DIR / ".env", env_file_encoding="utf-8", extra="ignore")

    # --- App ---
    APP_NAME: str = "Enterprise RAG"
    ENVIRONMENT: Literal["development", "production", "test"] = "development"
    LOG_LEVEL: str = "INFO"
    LOG_JSON: bool = True

    # --- Security ---
    SECRET_KEY: str = "change-me-in-production"
    ACCESS_TOKEN_EXPIRE_MINUTES: int = 60
    JWT_ALGORITHM: str = "HS256"
    ALLOW_REGISTRATION: bool = True
    # Explicit opt-in for a public demo: production normally refuses open
    # registration; with PUBLIC_DEMO=true it is allowed (per-user
    # workspaces keep testers' documents private from each other).
    PUBLIC_DEMO: bool = False
    # Manual kill switch for the free demo: when true, chat and registration
    # return 503 with a "temporarily shut down" message (health, login and
    # documents keep working). Flip it in the host's env vars (e.g. Render)
    # to shut the demo down instantly if usage grows; flip back to reopen.
    # The demo never goes paid: quota exhaustion shows the same style of
    # message instead of billing anyone.
    DEMO_SHUTDOWN: bool = False
    # Optional owner alert webhook: quota/shutdown events POST a small JSON
    # payload here (throttled to once/hour/event; failures ignored). Empty =
    # log warning + admin Audit tab entry only. No email/SMTP is sent.
    ALERT_WEBHOOK_URL: str = ""
    ADMIN_EMAIL: str = ""
    # --- Google sign-in (optional, free) ---
    # Empty client id/secret = feature off, email/password only. Create an
    # OAuth 2.0 Web client in Google Cloud Console (no billing/card needed)
    # and register the redirect URI below there exactly. Empty redirect URI
    # derives <this server>/api/auth/google/callback from the request, which
    # is fine locally; set it explicitly in production (proxies can hide the
    # public scheme/host from the app).
    GOOGLE_CLIENT_ID: str = ""
    GOOGLE_CLIENT_SECRET: str = ""
    GOOGLE_REDIRECT_URI: str = ""
    ADMIN_PASSWORD: str = ""
    CORS_ORIGINS: str = "http://localhost:5173,http://127.0.0.1:5173"

    # --- Rate limiting (requests per minute per user/IP) ---
    RATE_LIMIT_PER_MINUTE: int = 120
    CHAT_RATE_LIMIT_PER_MINUTE: int = 20
    # Strict limit for login/register (brute-force / signup-spam guard).
    AUTH_RATE_LIMIT_PER_MINUTE: int = 10

    # --- Storage ---
    DATA_DIR: Path = ROOT_DIR / "data"
    DATABASE_URL: str = ""  # empty -> SQLite inside DATA_DIR
    MAX_UPLOAD_MB: int = 20
    # Per-user workspace cap (regular users only; admins/shared unlimited).
    # 0 = unlimited.
    MAX_DOCUMENTS_PER_USER: int = 50

    # --- OCR (scanned PDFs) ---
    # Pages with no extractable text are rendered and OCR'd with Tesseract
    # (system binary: winget install -e --id UB-Mannheim.TesseractOCR on
    # Windows, apt install tesseract-ocr on Debian; the Docker image
    # includes it). Text PDFs never use OCR. OCR is slow (seconds/page)
    # and memory-heavy, hence the page cap — keep it low on small
    # instances (Render free has 512 MB RAM; render.yaml sets 20).
    OCR_ENABLED: bool = True
    OCR_MAX_PAGES: int = 50  # max scanned pages OCR'd per document
    OCR_LANGUAGE: str = "eng"  # Tesseract language code(s), e.g. "eng", "eng+hin"
    OCR_DPI: int = 200  # render resolution; higher = slower, rarely better
    OCR_TESSERACT_PATH: str = ""  # empty = PATH, then default Windows install folder

    # --- Redis (optional scaling layer) ---
    # Empty = single-process mode (in-process ingestion + rate limiting).
    # Set e.g. redis://localhost:6379/0 to use the ingestion queue + worker
    # (python -m backend.app.worker), shared rate limits and embedding cache.
    REDIS_URL: str = ""
    EMBEDDING_CACHE_TTL_SECONDS: int = 86400

    # --- LLM ---
    LLM_PROVIDER: Literal["ollama", "openai", "fake"] = "ollama"
    OLLAMA_BASE_URL: str = "http://localhost:11434"
    OLLAMA_MODEL: str = "qwen3:8b"  # alternative: qwen2.5:7b; lighter: qwen3.5:4b
    OPENAI_BASE_URL: str = "https://api.openai.com/v1"
    OPENAI_API_KEY: str = ""
    OPENAI_MODEL: str = "gpt-4o-mini"
    LLM_TEMPERATURE: float = 0.1
    LLM_TIMEOUT_SECONDS: int = 120
    # --- Hybrid local-first LLM (optional) ---
    # When LOCAL_LLM_BASE_URL is set (and LLM_PROVIDER is not fake), chat,
    # query-rewrite and judge calls first try a local model reached through
    # a token-protected proxy/tunnel in front of Ollama on your own machine
    # (see scripts/ollama_proxy.py — NEVER tunnel raw Ollama port 11434,
    # it has no auth). If the local endpoint is unreachable, times out on
    # the availability probe, or errors before producing any output, the
    # request transparently falls back to the configured provider above
    # (e.g. Groq). Empty base URL = feature off, behaviour unchanged.
    # Example: LOCAL_LLM_BASE_URL=https://your-tunnel.example.com/v1
    LOCAL_LLM_BASE_URL: str = ""
    LOCAL_LLM_MODEL: str = "qwen3:8b"
    LOCAL_LLM_API_KEY: str = ""  # bearer token the proxy requires
    # Availability-probe timeout: how long to wait to learn the laptop is
    # off before falling back. Generation itself uses LLM_TIMEOUT_SECONDS.
    LOCAL_LLM_TIMEOUT_SECONDS: float = 3.0

    # --- Embeddings ---
    EMBEDDING_PROVIDER: Literal["local", "sentence-transformers", "openai", "fake"] = "local"
    EMBEDDING_MODEL: str = "all-MiniLM-L6-v2"
    OPENAI_EMBEDDING_MODEL: str = "text-embedding-3-small"
    # Texts per embedding call during ingestion. The local ONNX model pads
    # every text to 256 tokens, so activation memory scales with batch
    # size; 16 is safe on a 512 MB instance (render.yaml sets 8) and still
    # fast locally. Raise it on bigger machines for throughput.
    EMBED_BATCH_SIZE: int = 16
    # Documents indexed concurrently in in-process mode. Each concurrent
    # ingestion holds its own embedding/Chroma working set, so 1 keeps
    # peak memory flat on small instances; uploads queue instead.
    INGESTION_WORKERS: int = 1

    # --- Retrieval ---
    CHUNK_SIZE: int = 1000
    CHUNK_OVERLAP: int = 150
    TOP_K_VECTOR: int = 20
    TOP_K_KEYWORD: int = 20
    TOP_K_FINAL: int = 5
    RRF_K: int = 60
    RERANKER: Literal["none", "embedding", "cross-encoder"] = "embedding"
    CROSS_ENCODER_MODEL: str = "cross-encoder/ms-marco-MiniLM-L-6-v2"
    QUERY_REWRITE: bool = True
    HISTORY_TURNS: int = 6

    # --- Evaluation / self-correction ---
    EVAL_ENABLED: bool = True
    SELF_CORRECTION: bool = True
    FAITHFULNESS_THRESHOLD: float = 0.6
    MAX_RETRIES: int = 1

    # --- Frontend ---
    FRONTEND_DIST: Path = ROOT_DIR / "frontend" / "dist"

    @field_validator("DATA_DIR", "FRONTEND_DIST", mode="after")
    @classmethod
    def _abs(cls, v: Path) -> Path:
        return v if v.is_absolute() else (ROOT_DIR / v)

    @property
    def cors_origins(self) -> List[str]:
        return [o.strip() for o in self.CORS_ORIGINS.split(",") if o.strip()]

    @property
    def database_url(self) -> str:
        if self.DATABASE_URL:
            url = self.DATABASE_URL
            # Render / Heroku style URLs -> SQLAlchemy + psycopg 3 driver
            if url.startswith("postgres://"):
                url = "postgresql://" + url[len("postgres://"):]
            if url.startswith("postgresql://"):
                url = "postgresql+psycopg://" + url[len("postgresql://"):]
            return url
        return f"sqlite:///{self.DATA_DIR / 'rag.db'}"

    @property
    def upload_dir(self) -> Path:
        return self.DATA_DIR / "uploads"

    @property
    def chroma_dir(self) -> Path:
        return self.DATA_DIR / "chroma"

    @property
    def max_upload_bytes(self) -> int:
        return self.MAX_UPLOAD_MB * 1024 * 1024

    def ensure_dirs(self) -> None:
        self.DATA_DIR.mkdir(parents=True, exist_ok=True)
        self.upload_dir.mkdir(parents=True, exist_ok=True)
        self.chroma_dir.mkdir(parents=True, exist_ok=True)

    def production_problems(self) -> List[str]:
        """Misconfigurations that must block a production start.

        Development/test are unaffected. Each check corresponds to a real
        foot-gun: open registration, fake LLM answers, missing API key,
        weak bootstrap admin, localhost CORS (frontend can't call the API
        or, worse, the deploy was never actually configured), and SQLite
        silently used where PostgreSQL was expected.
        """
        problems = []
        if self.ENVIRONMENT != "production":
            return problems
        if self.SECRET_KEY in ("", "change-me-in-production") or len(self.SECRET_KEY) < 32:
            problems.append("SECRET_KEY must be set to a random value of at least 32 characters")
        if "*" in self.cors_origins:
            problems.append("CORS_ORIGINS must not contain '*' in production")
        if any("localhost" in o or "127.0.0.1" in o for o in self.cors_origins):
            problems.append("CORS_ORIGINS still contains localhost; set it to the deployed frontend origin")
        if self.ALLOW_REGISTRATION and not self.PUBLIC_DEMO:
            problems.append(
                "ALLOW_REGISTRATION must be false in production (anyone could create an account); "
                "set PUBLIC_DEMO=true only for an intentional public demo"
            )
        if self.LLM_PROVIDER == "fake":
            problems.append("LLM_PROVIDER=fake returns canned answers; set ollama or openai")
        if self.LLM_PROVIDER == "openai" and not self.OPENAI_API_KEY:
            problems.append("LLM_PROVIDER=openai but OPENAI_API_KEY is empty")
        if self.LOCAL_LLM_BASE_URL and not self.LOCAL_LLM_API_KEY:
            problems.append(
                "LOCAL_LLM_BASE_URL is set but LOCAL_LLM_API_KEY is empty; "
                "the local proxy must require a bearer token (never expose raw Ollama)"
            )
        if self.LOCAL_LLM_BASE_URL and not (
            self.LOCAL_LLM_BASE_URL.startswith("https://")
            or "localhost" in self.LOCAL_LLM_BASE_URL
            or "127.0.0.1" in self.LOCAL_LLM_BASE_URL
        ):
            problems.append("LOCAL_LLM_BASE_URL must be https:// (the bearer token travels in a header)")
        if self.EMBEDDING_PROVIDER == "fake":
            problems.append("EMBEDDING_PROVIDER=fake gives meaningless search; set local or openai")
        if self.ADMIN_PASSWORD and (
            len(self.ADMIN_PASSWORD) < 12
            or self.ADMIN_PASSWORD.lower() in ("admin", "password", "changeme", "change-me")
        ):
            problems.append("ADMIN_PASSWORD is too weak; use at least 12 characters")
        if bool(self.GOOGLE_CLIENT_ID) != bool(self.GOOGLE_CLIENT_SECRET):
            problems.append(
                "GOOGLE_CLIENT_ID and GOOGLE_CLIENT_SECRET must be set together "
                "(or both empty to disable Google sign-in)"
            )
        if self.GOOGLE_REDIRECT_URI and not self.GOOGLE_REDIRECT_URI.startswith("https://"):
            problems.append("GOOGLE_REDIRECT_URI must be https:// in production")
        if not self.DATABASE_URL:
            problems.append(
                "DATABASE_URL is empty; production must use PostgreSQL "
                "(SQLite fallback would silently lose the shared database)"
            )
        return problems


SUPPORTED_EXTENSIONS = {".pdf", ".txt", ".md", ".docx"}


@lru_cache
def get_settings() -> Settings:
    return Settings()
