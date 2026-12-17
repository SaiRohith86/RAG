"""Free-tier guard: quota -> friendly shutdown message + owner alert;
DEMO_SHUTDOWN kill switch; alert throttling/webhook."""
import uuid

import httpx
import pytest

from backend.app.config import Settings, get_settings
from backend.app.services import alerts
from backend.app.services.embeddings import (
    DEMO_LIMIT_MESSAGE,
    DEMO_SHUTDOWN_MESSAGE,
    QuotaExceededError,
    raise_if_quota,
)
from backend.app.services.llm import LLMProvider, OpenAICompatibleProvider, set_llm

RAW_PROVIDER_TEXT = "Rate limit reached for model x in organization org-secret-123"


@pytest.fixture(autouse=True)
def _fresh_alert_throttle():
    alerts._reset_throttle_for_tests()
    yield
    alerts._reset_throttle_for_tests()


def _provider():
    return OpenAICompatibleProvider(Settings(OPENAI_API_KEY="test-key-never-shown"))


def _status_error(status, text):
    request = httpx.Request("POST", "https://api.groq.com/openai/v1/chat/completions")
    response = httpx.Response(status, text=text, request=request)
    return httpx.HTTPStatusError("err", request=request, response=response)


def test_openai_chat_429_becomes_friendly_shutdown_message(client, admin_headers, monkeypatch):
    def boom(*a, **k):
        raise _status_error(429, RAW_PROVIDER_TEXT)

    monkeypatch.setattr(httpx, "post", boom)
    with pytest.raises(QuotaExceededError) as excinfo:
        _provider().chat([{"role": "user", "content": "hi"}])
    assert str(excinfo.value) == DEMO_LIMIT_MESSAGE
    assert "org-secret-123" not in str(excinfo.value)
    assert "test-key-never-shown" not in str(excinfo.value)
    # Owner alert landed in the admin Audit tab.
    rows = client.get("/api/admin/audit?action=quota_exceeded", headers=admin_headers).json()
    assert rows and "quota" in rows[0]["details"].lower()


def test_openai_stream_429_becomes_friendly_shutdown_message(monkeypatch):
    class FakeStream:
        status_code = 429

        def __enter__(self):
            return self

        def __exit__(self, *a):
            return False

        def read(self):
            return RAW_PROVIDER_TEXT.encode()

    monkeypatch.setattr(httpx, "stream", lambda *a, **k: FakeStream())
    with pytest.raises(QuotaExceededError) as excinfo:
        list(_provider().stream([{"role": "user", "content": "hi"}]))
    assert str(excinfo.value) == DEMO_LIMIT_MESSAGE
    assert "org-secret-123" not in str(excinfo.value)


def test_quota_text_detected_and_plain_errors_untouched():
    with pytest.raises(QuotaExceededError):
        raise_if_quota(400, "You exceeded your current quota, please check your plan")
    raise_if_quota(500, "internal server error")  # no raise
    raise_if_quota(401, "invalid api key")  # no raise


class _QuotaLLM(LLMProvider):
    name = "quota"
    model = "quota-model"

    def chat(self, messages, temperature=None):
        raise QuotaExceededError()

    def stream(self, messages, temperature=None):
        raise QuotaExceededError()
        yield  # pragma: no cover


def test_chat_quota_returns_503_and_saves_no_turn(client, admin_headers):
    tag = uuid.uuid4().hex[:8]
    r = client.post("/api/documents", headers=admin_headers,
                    files={"files": (f"quota-{tag}.txt", f"The {tag} quota fact is blue. ".encode() * 5)})
    assert r.status_code == 202, r.text
    set_llm(_QuotaLLM())
    try:
        r = client.post("/api/chat", headers=admin_headers,
                        json={"message": f"What is the {tag} quota fact?"})
        assert r.status_code == 503, r.text
        assert r.json()["detail"] == DEMO_LIMIT_MESSAGE

        r = client.post("/api/chat/stream", headers=admin_headers,
                        json={"message": f"What is the {tag} quota fact?"})
        assert r.status_code == 200, r.text
        assert "event: error" in r.text and DEMO_LIMIT_MESSAGE in r.text
        assert "event: done" not in r.text
    finally:
        set_llm(None)
    # No partial turn was saved to history.
    for conv in client.get("/api/chat/conversations", headers=admin_headers).json():
        detail = client.get(f"/api/chat/conversations/{conv['id']}", headers=admin_headers).json()
        assert all("quota fact" not in m["content"] for m in detail["messages"])


def test_demo_shutdown_blocks_chat_and_registration_only(client, admin_headers):
    settings = get_settings()
    settings.DEMO_SHUTDOWN = True
    try:
        r = client.post("/api/chat", headers=admin_headers, json={"message": "hello"})
        assert r.status_code == 503 and r.json()["detail"] == DEMO_SHUTDOWN_MESSAGE
        r = client.post("/api/chat/stream", headers=admin_headers, json={"message": "hello"})
        assert r.status_code == 503 and r.json()["detail"] == DEMO_SHUTDOWN_MESSAGE
        r = client.post("/api/auth/register",
                        json={"email": f"sd-{uuid.uuid4().hex[:8]}@example.com",
                              "password": "UserPass123!"})
        assert r.status_code == 503 and r.json()["detail"] == DEMO_SHUTDOWN_MESSAGE
        # Health, login and documents keep working.
        assert client.get("/health").status_code == 200
        assert client.post("/api/auth/login/json",
                           json={"email": "admin@example.com",
                                 "password": "AdminPass123!"}).status_code == 200
        assert client.get("/api/documents", headers=admin_headers).status_code == 200
    finally:
        settings.DEMO_SHUTDOWN = False
    rows = client.get("/api/admin/audit?action=demo_shutdown", headers=admin_headers).json()
    assert rows, "shutdown alert should be in the Audit tab"


def test_notify_owner_throttled_and_webhook_payload(monkeypatch):
    audited = []
    monkeypatch.setattr(alerts, "record_audit",
                        lambda *a, **k: audited.append(a[2] if len(a) > 2 else k.get("action")))
    assert alerts.notify_owner("quota_exceeded", "first") is True
    assert alerts.notify_owner("quota_exceeded", "second") is False  # throttled
    assert alerts.notify_owner("demo_shutdown", "other event") is True
    assert audited == ["quota_exceeded", "demo_shutdown"]

    sent = {}
    monkeypatch.setattr(alerts.httpx, "post",
                        lambda url, timeout=None, json=None: sent.update(url=url, json=json))
    alerts._send_webhook("https://example.com/hook", "quota_exceeded", "details here")
    assert sent["url"] == "https://example.com/hook"
    assert sent["json"]["event"] == "quota_exceeded"
    assert "api" not in str(sent["json"]).lower().replace("alert", "")
