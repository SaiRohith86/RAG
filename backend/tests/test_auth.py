import uuid

from backend.tests.conftest import login


def _email() -> str:
    return f"user-{uuid.uuid4().hex[:8]}@example.com"


def test_health(client):
    r = client.get("/health")
    assert r.status_code == 200 and r.json()["status"] == "ok"
    assert "X-Request-ID" in r.headers


def test_ready_with_fake_providers(client):
    r = client.get("/ready")
    body = r.json()
    assert body["checks"]["database"]["ok"]
    assert body["checks"]["llm"]["ok"]


def test_bootstrapped_admin_can_login(client):
    headers = login(client)
    me = client.get("/api/auth/me", headers=headers).json()
    assert me["role"] == "admin"


def test_register_login_and_roles(client, admin_headers):
    email = _email()
    r = client.post("/api/auth/register", json={"email": email, "password": "Password123", "full_name": "Test"})
    assert r.status_code == 201, r.text
    assert r.json()["user"]["role"] == "user"  # admin already exists -> normal user
    headers = login(client, email, "Password123")
    # normal users upload into their own private workspace (not shared),
    # but still cannot see admin traces
    files = {"files": ("a.txt", b"hello world, private workspace", "text/plain")}
    r = client.post("/api/documents", files=files, headers=headers)
    assert r.status_code == 202, r.text
    assert r.json()[0]["owner_id"] is not None
    assert client.get("/api/admin/traces", headers=headers).status_code == 403
    # but can list documents
    assert client.get("/api/documents", headers=headers).status_code == 200


def test_duplicate_registration_and_bad_password(client):
    email = _email()
    assert client.post("/api/auth/register", json={"email": email, "password": "Password123"}).status_code == 201
    assert client.post("/api/auth/register", json={"email": email, "password": "Password123"}).status_code == 409
    r = client.post("/api/auth/login/json", json={"email": email, "password": "wrong-password"})
    assert r.status_code == 401


def test_short_password_rejected(client):
    r = client.post("/api/auth/register", json={"email": _email(), "password": "short"})
    assert r.status_code == 422


def test_requires_token(client):
    assert client.get("/api/documents").status_code == 401
    assert client.get("/api/documents", headers={"Authorization": "Bearer not-a-jwt"}).status_code == 401


def test_admin_can_disable_user(client, admin_headers):
    email = _email()
    uid = client.post("/api/auth/register", json={"email": email, "password": "Password123"}).json()["user"]["id"]
    r = client.patch(f"/api/auth/users/{uid}", json={"is_active": False}, headers=admin_headers)
    assert r.status_code == 200 and r.json()["is_active"] is False
    assert client.post("/api/auth/login/json", json={"email": email, "password": "Password123"}).status_code == 403


def test_rate_limit(client, monkeypatch):
    from backend.app.config import get_settings

    monkeypatch.setattr(get_settings(), "AUTH_RATE_LIMIT_PER_MINUTE", 3)
    codes = [client.post("/api/auth/login/json", json={"email": "x@example.com", "password": "nope"}).status_code
             for _ in range(5)]
    assert 429 in codes
