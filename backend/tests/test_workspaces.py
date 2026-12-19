"""Per-user workspaces: private uploads, shared library, scoped duplicates."""
import uuid


def _register(client):
    email = f"ws-{uuid.uuid4().hex[:8]}@example.com"
    r = client.post("/api/auth/register",
                    json={"email": email, "password": "UserPass123!", "full_name": "WS User"})
    assert r.status_code == 201, r.text
    return {"Authorization": f"Bearer {r.json()['access_token']}"}, r.json()["user"]["id"]


def _upload(client, headers, name, text):
    r = client.post("/api/documents", headers=headers,
                    files={"files": (name, text.encode())})
    assert r.status_code == 202, r.text
    return r.json()[0]


def _ask(client, headers, question):
    r = client.post("/api/chat", headers=headers, json={"message": question})
    assert r.status_code == 200, r.text
    return r.json()


def test_private_doc_isolated_from_other_users(client, admin_headers):
    tag = uuid.uuid4().hex[:8]
    a_headers, a_id = _register(client)
    b_headers, _ = _register(client)
    doc = _upload(client, a_headers, f"private-{tag}.txt",
                  f"The {tag} quoril vault combination is PLUM-{tag}. " * 5)
    assert doc["owner_id"] == a_id

    # Owner can list, fetch, detail and get cited answers from it.
    assert doc["id"] in [d["id"] for d in client.get("/api/documents", headers=a_headers).json()]
    assert client.get(f"/api/documents/{doc['id']}", headers=a_headers).status_code == 200
    assert client.get(f"/api/documents/{doc['id']}/detail", headers=a_headers).status_code == 200
    result = _ask(client, a_headers, f"What is the {tag} quoril vault combination?")
    assert any(c["document_id"] == doc["id"] for c in result["citations"])

    # Another user: not listed, 404 everywhere (no existence leak),
    # never retrieved or cited, secret never in the answer.
    assert doc["id"] not in [d["id"] for d in client.get("/api/documents", headers=b_headers).json()]
    assert client.get(f"/api/documents/{doc['id']}", headers=b_headers).status_code == 404
    assert client.get(f"/api/documents/{doc['id']}/detail", headers=b_headers).status_code == 404
    assert client.post(f"/api/documents/{doc['id']}/reindex", headers=b_headers).status_code == 404
    assert client.delete(f"/api/documents/{doc['id']}", headers=b_headers).status_code == 404
    result = _ask(client, b_headers, f"What is the {tag} quoril vault combination?")
    assert all(c["document_id"] != doc["id"] for c in result["citations"])
    assert f"PLUM-{tag}" not in result["answer"]

    # Privacy: admins cannot see or retrieve private workspaces either —
    # aggregate stats only (see test_privacy.py).
    assert doc["id"] not in [d["id"] for d in client.get("/api/documents", headers=admin_headers).json()]
    result = _ask(client, admin_headers, f"What is the {tag} quoril vault combination?")
    assert all(c["document_id"] != doc["id"] for c in result["citations"])
    assert f"PLUM-{tag}" not in result["answer"]


def test_shared_doc_visible_to_all_but_managed_by_admin(client, admin_headers):
    tag = uuid.uuid4().hex[:8]
    doc = _upload(client, admin_headers, f"shared-{tag}.txt",
                  f"The shared {tag} library opens at dawn every day. " * 5)
    assert doc["owner_id"] is None  # admin upload = shared library
    for _ in range(2):
        headers, _uid = _register(client)
        assert doc["id"] in [d["id"] for d in client.get("/api/documents", headers=headers).json()]
        result = _ask(client, headers, f"When does the shared {tag} library open?")
        assert any(c["document_id"] == doc["id"] for c in result["citations"])
        # Readable but not theirs to manage.
        assert client.delete(f"/api/documents/{doc['id']}", headers=headers).status_code == 403
        assert client.post(f"/api/documents/{doc['id']}/reindex", headers=headers).status_code == 403
        assert client.get(f"/api/documents/{doc['id']}/detail", headers=headers).status_code == 403


def test_duplicate_detection_scoped_per_owner(client, admin_headers):
    tag = uuid.uuid4().hex[:8]
    text = f"Identical {tag} content uploaded by several people. " * 5
    a_headers, _ = _register(client)
    b_headers, _ = _register(client)
    _upload(client, a_headers, f"dup-a-{tag}.txt", text)
    _upload(client, b_headers, f"dup-b-{tag}.txt", text)       # other user: fine
    _upload(client, admin_headers, f"dup-shared-{tag}.txt", text)  # shared: fine
    for headers in (a_headers, b_headers, admin_headers):       # same scope: blocked
        r = client.post("/api/documents", headers=headers,
                        files={"files": (f"dup-again-{tag}.txt", text.encode())})
        assert r.status_code == 409, r.text


def test_user_can_reindex_and_delete_own_doc(client):
    tag = uuid.uuid4().hex[:8]
    headers, _ = _register(client)
    doc = _upload(client, headers, f"mine-{tag}.txt", f"My own {tag} notes. " * 5)
    r = client.post(f"/api/documents/{doc['id']}/reindex", headers=headers)
    assert r.status_code == 202, r.text
    assert client.delete(f"/api/documents/{doc['id']}", headers=headers).status_code == 204
    assert doc["id"] not in [d["id"] for d in client.get("/api/documents", headers=headers).json()]


def test_workspace_document_limit(client, monkeypatch):
    from backend.app.config import get_settings

    monkeypatch.setattr(get_settings(), "MAX_DOCUMENTS_PER_USER", 1)
    tag = uuid.uuid4().hex[:8]
    headers, _ = _register(client)
    _upload(client, headers, f"limit1-{tag}.txt", f"First {tag} doc. " * 5)
    r = client.post("/api/documents", headers=headers,
                    files={"files": (f"limit2-{tag}.txt", f"Second {tag} doc. ".encode() * 5)})
    assert r.status_code == 403 and "limit" in r.json()["detail"].lower()


def test_visibility_change_rejected_for_private_doc(client, admin_headers):
    tag = uuid.uuid4().hex[:8]
    headers, _ = _register(client)
    doc = _upload(client, headers, f"vis-{tag}.txt", f"Private {tag} visibility doc. " * 5)
    r = client.patch(f"/api/documents/{doc['id']}/visibility", headers=admin_headers,
                     json={"visibility": "all"})
    # 404, not 400: private docs do not exist as far as admins are concerned.
    assert r.status_code == 404, r.text


def test_public_demo_allows_registration_in_production():
    from backend.app.config import Settings

    base = dict(ENVIRONMENT="production", SECRET_KEY="x" * 40,
                CORS_ORIGINS="https://rag.example.com", ALLOW_REGISTRATION=True,
                LLM_PROVIDER="ollama", EMBEDDING_PROVIDER="local",
                DATABASE_URL="postgresql://u:p@host/db")
    assert any("ALLOW_REGISTRATION" in p for p in Settings(**base).production_problems())
    assert Settings(**base, PUBLIC_DEMO=True).production_problems() == []
