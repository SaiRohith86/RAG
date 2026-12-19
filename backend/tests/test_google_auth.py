"""Google sign-in: status, redirect, callback create/link, exchange.

Google's token/userinfo calls are monkeypatched — no network, no real
credentials. The app must issue the same JWT as password login.
"""
import uuid
from urllib.parse import parse_qs, urlparse

import pytest

from backend.app.api import auth as auth_api
from backend.app.config import get_settings


@pytest.fixture
def google_on(monkeypatch):
    s = get_settings()
    monkeypatch.setattr(s, "GOOGLE_CLIENT_ID", "test-client-id")
    monkeypatch.setattr(s, "GOOGLE_CLIENT_SECRET", "test-client-secret")
    monkeypatch.setattr(s, "GOOGLE_REDIRECT_URI",
                        "https://rag.example.com/api/auth/google/callback")
    return s


def _fake_google(monkeypatch, info):
    monkeypatch.setattr(auth_api, "_exchange_code", lambda code, uri: "fake-access")
    monkeypatch.setattr(auth_api, "_fetch_userinfo", lambda token: info)


def _callback(client, monkeypatch, info):
    _fake_google(monkeypatch, info)
    state = auth_api._make_state()
    return client.get("/api/auth/google/callback",
                      params={"code": "fake-code", "state": state},
                      follow_redirects=False)


def test_google_disabled_by_default(client):
    assert client.get("/api/auth/google/status").json() == {"enabled": False}
    assert client.get("/api/auth/google/login", follow_redirects=False).status_code == 404


def test_google_login_redirects_with_state(client, google_on):
    assert client.get("/api/auth/google/status").json() == {"enabled": True}
    r = client.get("/api/auth/google/login", follow_redirects=False)
    assert r.status_code == 302
    url = urlparse(r.headers["location"])
    assert url.netloc == "accounts.google.com"
    q = parse_qs(url.query)
    assert q["client_id"] == ["test-client-id"]
    assert q["redirect_uri"] == ["https://rag.example.com/api/auth/google/callback"]
    assert q["scope"] == ["openid email profile"]
    assert auth_api._check_state(q["state"][0])


def test_google_callback_creates_user_and_exchange_issues_jwt(client, google_on, monkeypatch):
    tag = uuid.uuid4().hex[:8]
    email = f"google-{tag}@example.com"
    r = _callback(client, monkeypatch,
                  {"sub": f"sub-{tag}", "email": email, "email_verified": True,
                   "name": "Google User"})
    assert r.status_code == 302 and "google=1" in r.headers["location"]
    assert "google_login_token" in r.cookies
    # SPA exchange: cookie -> normal TokenOut, cookie cleared afterwards.
    r2 = client.post("/api/auth/google/exchange")
    assert r2.status_code == 200, r2.text
    body = r2.json()
    assert body["user"]["email"] == email and body["user"]["role"] == "user"
    headers = {"Authorization": f"Bearer {body['access_token']}"}
    assert client.get("/api/auth/me", headers=headers).json()["email"] == email
    # Second sign-in with the same Google account logs into the same user.
    r3 = _callback(client, monkeypatch,
                   {"sub": f"sub-{tag}", "email": email, "email_verified": True,
                    "name": "Google User"})
    assert r3.status_code == 302
    assert client.post("/api/auth/google/exchange").json()["user"]["id"] == body["user"]["id"]


def test_google_links_existing_password_account(client, google_on, monkeypatch):
    tag = uuid.uuid4().hex[:8]
    email = f"link-{tag}@example.com"
    r = client.post("/api/auth/register",
                    json={"email": email, "password": "UserPass123!", "full_name": ""})
    assert r.status_code == 201
    user_id = r.json()["user"]["id"]
    r = _callback(client, monkeypatch,
                  {"sub": f"sub-link-{tag}", "email": email, "email_verified": True,
                   "name": "Linked Name"})
    assert r.status_code == 302
    body = client.post("/api/auth/google/exchange").json()
    assert body["user"]["id"] == user_id  # same account, not a duplicate
    assert body["user"]["full_name"] == "Linked Name"
    # Password login still works for the linked account.
    assert client.post("/api/auth/login/json",
                       json={"email": email, "password": "UserPass123!"}).status_code == 200


def test_google_rejects_unverified_email_and_bad_state(client, google_on, monkeypatch):
    tag = uuid.uuid4().hex[:8]
    r = _callback(client, monkeypatch,
                  {"sub": f"sub-{tag}", "email": f"unv-{tag}@example.com",
                   "email_verified": False})
    assert r.status_code == 302 and "google_error" in r.headers["location"]
    assert client.post("/api/auth/google/exchange").status_code == 401
    _fake_google(monkeypatch, {"sub": "x", "email": "x@example.com", "email_verified": True})
    r = client.get("/api/auth/google/callback",
                   params={"code": "fake", "state": "tampered"}, follow_redirects=False)
    assert r.status_code == 302 and "google_error" in r.headers["location"]


def test_google_new_user_respects_registration_gate(client, google_on, monkeypatch):
    tag = uuid.uuid4().hex[:8]
    monkeypatch.setattr(get_settings(), "ALLOW_REGISTRATION", False)
    r = _callback(client, monkeypatch,
                  {"sub": f"sub-{tag}", "email": f"gate-{tag}@example.com",
                   "email_verified": True})
    assert r.status_code == 302 and "google_error" in r.headers["location"]


def test_google_config_production_problems():
    from backend.app.config import Settings

    base = dict(ENVIRONMENT="production", SECRET_KEY="x" * 40,
                CORS_ORIGINS="https://rag.example.com", ALLOW_REGISTRATION=False,
                LLM_PROVIDER="ollama", EMBEDDING_PROVIDER="local",
                DATABASE_URL="postgresql://u:p@host/db")
    assert any("GOOGLE_CLIENT" in p for p in
               Settings(**base, GOOGLE_CLIENT_ID="only-id").production_problems())
    assert any("GOOGLE_REDIRECT_URI" in p for p in Settings(
        **base, GOOGLE_CLIENT_ID="id", GOOGLE_CLIENT_SECRET="secret",
        GOOGLE_REDIRECT_URI="http://rag.example.com/cb").production_problems())
    assert Settings(**base, GOOGLE_CLIENT_ID="id", GOOGLE_CLIENT_SECRET="secret",
                    GOOGLE_REDIRECT_URI="https://rag.example.com/cb").production_problems() == []
