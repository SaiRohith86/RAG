"""Ollama provider: think:false for Qwen3-family models, <think> stripping, clear errors."""
import json

import httpx

from backend.app.config import Settings
from backend.app.services.llm import OllamaProvider


class FakeResp:
    def __init__(self, code, body):
        self.status_code = code
        self._body = body
        self.text = json.dumps(body)

    def json(self):
        return self._body

    def raise_for_status(self):
        if self.status_code >= 400:
            raise httpx.HTTPStatusError("err", request=None, response=None)


def test_qwen3_sends_think_false_and_strips(monkeypatch):
    sent = {}

    def fake_post(url, json=None, timeout=None):
        sent.update(json)
        return FakeResp(200, {"message": {"content": "<think>internal</think>Final answer [1]"}})

    monkeypatch.setattr(httpx, "post", fake_post)
    p = OllamaProvider(Settings(OLLAMA_MODEL="qwen3:8b"))
    assert p.chat([{"role": "user", "content": "hi"}]) == "Final answer [1]"
    assert sent["think"] is False and sent["model"] == "qwen3:8b"


def test_non_thinking_model_has_no_think_flag(monkeypatch):
    sent = {}
    monkeypatch.setattr(httpx, "post", lambda url, json=None, timeout=None: (sent.update(json),
                        FakeResp(200, {"message": {"content": "ok"}}))[1])
    OllamaProvider(Settings(OLLAMA_MODEL="qwen2.5:7b")).chat([{"role": "user", "content": "hi"}])
    assert "think" not in sent


def test_health_reports_missing_model(monkeypatch):
    monkeypatch.setattr(httpx, "get", lambda url, timeout=None: FakeResp(200, {"models": [{"name": "qwen2.5:7b"}]}))
    ok, msg = OllamaProvider(Settings(OLLAMA_MODEL="qwen3:8b")).health()
    assert not ok and "ollama pull qwen3:8b" in msg and "qwen2.5:7b" in msg
    ok, _ = OllamaProvider(Settings(OLLAMA_MODEL="qwen2.5:7b")).health()
    assert ok


def test_health_when_ollama_down(monkeypatch):
    def boom(url, timeout=None):
        raise httpx.ConnectError("refused")

    monkeypatch.setattr(httpx, "get", boom)
    ok, msg = OllamaProvider(Settings()).health()
    assert not ok and "Cannot reach Ollama" in msg
