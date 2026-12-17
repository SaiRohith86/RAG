"""start.py must launch the ingestion worker exactly when REDIS_URL is set.

Regression: with REDIS_URL configured, uploads go to the Redis queue, but
start.py never started `backend.app.worker`, so documents stayed at
"uploaded" forever.
"""
import importlib.util

from backend.app.config import ROOT_DIR

_spec = importlib.util.spec_from_file_location("rag_start", ROOT_DIR / "start.py")
start = importlib.util.module_from_spec(_spec)
_spec.loader.exec_module(start)


def test_worker_started_when_redis_url_in_env_file(monkeypatch):
    monkeypatch.delenv("REDIS_URL", raising=False)
    assert start.should_start_worker({"REDIS_URL": "redis://localhost:6380/0"})
    assert start.should_start_worker({"REDIS_URL": "  'redis://localhost:6379/0'  "})


def test_worker_not_started_without_redis(monkeypatch):
    monkeypatch.delenv("REDIS_URL", raising=False)
    assert not start.should_start_worker({})
    assert not start.should_start_worker({"REDIS_URL": ""})
    assert not start.should_start_worker({"REDIS_URL": "   "})


def test_environment_redis_url_wins_over_env_file(monkeypatch):
    monkeypatch.setenv("REDIS_URL", "redis://localhost:6379/0")
    assert start.should_start_worker({})
    monkeypatch.setenv("REDIS_URL", "")
    assert not start.should_start_worker({"REDIS_URL": "redis://localhost:6379/0"})
