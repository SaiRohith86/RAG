"""Hybrid local-first LLM: local success, fallback paths, mid-stream rule,
feature-off unchanged, /ready non-blocking, proxy auth."""
import importlib.util
from pathlib import Path

import httpx
import pytest

from backend.app.config import Settings
from backend.app.services.embeddings import ProviderError, QuotaExceededError
from backend.app.services.llm import (
    HybridLLMProvider,
    LLMProvider,
    LocalLLMProvider,
    OpenAICompatibleProvider,
    build_llm_provider,
    set_llm,
)

MSGS = [{"role": "user", "content": "hi"}]


class Stub(LLMProvider):
    def __init__(self, name, reply=None, error=None, pieces=None, avail=True):
        self.name, self.model = name, f"{name}-model"
        self.reply, self.error, self.pieces, self.avail = reply, error, pieces, avail
        self.calls = 0

    def available(self):
        return self.avail

    def chat(self, messages, temperature=None):
        self.calls += 1
        if self.error:
            raise self.error
        return self.reply

    def stream(self, messages, temperature=None):
        self.calls += 1
        for piece in self.pieces or []:
            if isinstance(piece, Exception):
                raise piece
            yield piece
        if self.error:
            raise self.error


def hybrid(local, cloud):
    return HybridLLMProvider(local, cloud)


def test_local_success_never_touches_cloud():
    local, cloud = Stub("local", reply="from laptop"), Stub("cloud", reply="from groq")
    assert hybrid(local, cloud).chat(MSGS) == "from laptop"
    assert cloud.calls == 0


def test_local_offline_falls_back_to_cloud():
    local, cloud = Stub("local", reply="x", avail=False), Stub("cloud", reply="from groq")
    assert hybrid(local, cloud).chat(MSGS) == "from groq"


def test_local_error_before_output_falls_back():
    local = Stub("local", error=ProviderError("502 from tunnel"))
    cloud = Stub("cloud", reply="from groq")
    assert hybrid(local, cloud).chat(MSGS) == "from groq"


def test_cloud_quota_still_friendly_after_fallback():
    local = Stub("local", avail=False)
    cloud = Stub("cloud", error=QuotaExceededError())
    with pytest.raises(QuotaExceededError):
        hybrid(local, cloud).chat(MSGS)


def test_stream_local_success_and_pre_token_fallback():
    local, cloud = Stub("local", pieces=["a", "b"]), Stub("cloud", pieces=["c"])
    assert list(hybrid(local, cloud).stream(MSGS)) == ["a", "b"]
    assert cloud.calls == 0
    local2 = Stub("local", pieces=[ProviderError("died instantly")])
    assert list(hybrid(local2, cloud).stream(MSGS)) == ["c"]


def test_stream_mid_answer_failure_surfaces_not_restarts():
    local = Stub("local", pieces=["partial ", ProviderError("dropped")])
    cloud = Stub("cloud", pieces=["full cloud answer"])
    got = []
    with pytest.raises(ProviderError, match="mid-answer"):
        for piece in hybrid(local, cloud).stream(MSGS):
            got.append(piece)
    assert got == ["partial "]
    assert cloud.calls == 0  # never silently restarted on cloud


def test_feature_off_is_unchanged():
    s = Settings(LLM_PROVIDER="openai", OPENAI_API_KEY="k", LOCAL_LLM_BASE_URL="")
    assert isinstance(build_llm_provider(s), OpenAICompatibleProvider)
    s2 = Settings(LLM_PROVIDER="openai", OPENAI_API_KEY="k",
                  LOCAL_LLM_BASE_URL="https://tunnel.example/v1", LOCAL_LLM_API_KEY="tok")
    assert isinstance(build_llm_provider(s2), HybridLLMProvider)
    s3 = Settings(LLM_PROVIDER="fake", LOCAL_LLM_BASE_URL="https://t.example/v1")
    assert build_llm_provider(s3).name == "fake"


def test_local_probe_sends_bearer_and_times_out_to_unavailable(monkeypatch):
    seen = {}

    class Resp:
        status_code = 200

    def fake_get(url, headers=None, timeout=None):
        seen.update(url=url, headers=headers, timeout=timeout)
        return Resp()

    monkeypatch.setattr(httpx, "get", fake_get)
    s = Settings(LOCAL_LLM_BASE_URL="https://tunnel.example/v1", LOCAL_LLM_API_KEY="secret-tok",
                 LOCAL_LLM_TIMEOUT_SECONDS=3)
    assert LocalLLMProvider(s).available() is True
    assert seen["url"] == "https://tunnel.example/v1/models"
    assert seen["headers"] == {"Authorization": "Bearer secret-tok"}
    assert seen["timeout"] == 3

    def boom(*a, **k):
        raise httpx.ConnectTimeout("laptop off")

    monkeypatch.setattr(httpx, "get", boom)
    assert LocalLLMProvider(s).available() is False  # timeout -> fallback, not a hang


def test_ready_reports_local_offline_without_failing(client):
    local, cloud = Stub("local", avail=False), Stub("cloud", reply="ok")
    cloud.health = lambda: (True, "LLM API reachable")
    set_llm(hybrid(local, cloud))
    try:
        r = client.get("/ready")
    finally:
        set_llm(None)
    assert r.status_code == 200
    body = r.json()
    assert body["checks"]["local_llm"]["configured"] is True
    assert body["checks"]["local_llm"]["reachable"] is False
    assert body["checks"]["llm"]["ok"] is True


def test_proxy_auth_and_allowlist():
    spec = importlib.util.spec_from_file_location(
        "ollama_proxy", Path(__file__).resolve().parents[2] / "scripts" / "ollama_proxy.py")
    proxy = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(proxy)
    assert proxy.authorized("Bearer abc", "abc") is True
    assert proxy.authorized("Bearer wrong", "abc") is False
    assert proxy.authorized("", "abc") is False
    assert proxy.authorized("Bearer abc", "") is False
    assert proxy.ALLOWED == {("POST", "/v1/chat/completions"), ("GET", "/v1/models")}
