from backend.app.config import Settings


def test_production_rejects_insecure_settings():
    s = Settings(ENVIRONMENT="production", SECRET_KEY="change-me-in-production", CORS_ORIGINS="*")
    problems = s.production_problems()
    assert any("SECRET_KEY" in p for p in problems) and any("CORS" in p for p in problems)
    ok = Settings(
        ENVIRONMENT="production", SECRET_KEY="x" * 40,
        CORS_ORIGINS="https://rag.example.com", ALLOW_REGISTRATION=False,
        LLM_PROVIDER="openai", OPENAI_API_KEY="sk-test", EMBEDDING_PROVIDER="local",
        ADMIN_PASSWORD="a-strong-password-123",
        DATABASE_URL="postgresql://rag:secret@db:5432/rag",
    )
    assert ok.production_problems() == []


def test_production_problems_cover_basics():
    base = dict(
        ENVIRONMENT="production", SECRET_KEY="x" * 40,
        CORS_ORIGINS="https://rag.example.com", ALLOW_REGISTRATION=False,
        LLM_PROVIDER="ollama", EMBEDDING_PROVIDER="local", DATABASE_URL="postgresql://rag:s@db:5432/rag",
    )
    cases = [
        ({"ALLOW_REGISTRATION": True}, "ALLOW_REGISTRATION"),
        ({"LLM_PROVIDER": "fake"}, "LLM_PROVIDER=fake"),
        ({"LLM_PROVIDER": "openai", "OPENAI_API_KEY": ""}, "OPENAI_API_KEY"),
        ({"ADMIN_PASSWORD": "short"}, "ADMIN_PASSWORD"),
        ({"CORS_ORIGINS": "http://localhost:5173"}, "localhost"),
        ({"DATABASE_URL": ""}, "DATABASE_URL"),
    ]
    for override, needle in cases:
        problems = Settings(**{**base, **override}).production_problems()
        assert any(needle in p for p in problems), (override, problems)
    # Development is never blocked by these.
    assert Settings(ENVIRONMENT="development", ALLOW_REGISTRATION=True,
                    LLM_PROVIDER="fake", DATABASE_URL="").production_problems() == []


def test_database_url_normalisation():
    assert Settings(DATABASE_URL="postgres://u:p@h:5432/db").database_url == "postgresql+psycopg://u:p@h:5432/db"
    assert Settings(DATABASE_URL="").database_url.startswith("sqlite:///")


def test_default_ollama_model():
    assert Settings(_env_file=None).OLLAMA_MODEL == "qwen3:8b"


def test_env_file_is_absolute_project_root(monkeypatch, tmp_path):
    """Launching from backend/ must not pick up a stale backend/.env.

    Regression: env_file=".env" was cwd-relative, so starting uvicorn from
    backend/ (where a stale .env with empty DATABASE_URL sat) silently fell
    back to SQLite instead of the configured PostgreSQL.
    """
    from pathlib import Path

    from backend.app.config import ROOT_DIR

    env_file = Path(Settings.model_config["env_file"])
    assert env_file.is_absolute()
    assert env_file == ROOT_DIR / ".env"

    # A stale .env in the cwd must be ignored entirely.
    (tmp_path / ".env").write_text("DATABASE_URL=sqlite:///stale-marker.db\n", encoding="utf-8")
    monkeypatch.chdir(tmp_path)
    monkeypatch.delenv("DATABASE_URL", raising=False)
    assert "stale-marker" not in Settings().DATABASE_URL
