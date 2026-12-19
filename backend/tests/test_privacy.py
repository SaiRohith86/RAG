"""Privacy: admins get aggregate stats only for private workspaces.

A private document's filename, chunks and content, and its owner's chat
questions/answers/traces, must be unreadable by an admin through every
API surface: documents list/get/detail/reindex/delete/visibility, chat
retrieval, admin traces/detail/unanswered, audit details, feedback.
Shared-library documents stay fully admin-visible.
"""
import uuid


def _register(client):
    email = f"priv-{uuid.uuid4().hex[:8]}@example.com"
    r = client.post("/api/auth/register",
                    json={"email": email, "password": "UserPass123!", "full_name": "Priv"})
    assert r.status_code == 201, r.text
    return email, {"Authorization": f"Bearer {r.json()['access_token']}"}


def _upload(client, headers, name, text):
    r = client.post("/api/documents", headers=headers, files={"files": (name, text.encode())})
    assert r.status_code == 202, r.text
    return r.json()[0]


def _ask(client, headers, question):
    r = client.post("/api/chat", headers=headers, json={"message": question})
    assert r.status_code == 200, r.text
    return r.json()


def test_admin_cannot_read_private_document_anywhere(client, admin_headers):
    tag = uuid.uuid4().hex[:8]
    _, user_headers = _register(client)
    doc = _upload(client, user_headers, f"secret-notes-{tag}.txt",
                  f"The {tag} private diary code is MANGO-{tag}. " * 5)

    assert doc["id"] not in [d["id"] for d in
                             client.get("/api/documents", headers=admin_headers).json()]
    assert client.get(f"/api/documents/{doc['id']}", headers=admin_headers).status_code == 404
    detail = client.get(f"/api/documents/{doc['id']}/detail", headers=admin_headers)
    assert detail.status_code == 404 and f"MANGO-{tag}" not in detail.text
    assert client.post(f"/api/documents/{doc['id']}/reindex",
                       headers=admin_headers).status_code == 404
    assert client.delete(f"/api/documents/{doc['id']}",
                         headers=admin_headers).status_code == 404
    assert client.patch(f"/api/documents/{doc['id']}/visibility", headers=admin_headers,
                        json={"visibility": "all"}).status_code == 404
    # Chat retrieval for the admin never cites or leaks it.
    result = _ask(client, admin_headers, f"What is the {tag} private diary code?")
    assert all(c["document_id"] != doc["id"] for c in result["citations"])
    assert f"MANGO-{tag}" not in result["answer"]
    # Owner still has full access.
    assert client.get(f"/api/documents/{doc['id']}/detail",
                      headers=user_headers).status_code == 200


def test_admin_cannot_read_user_questions_or_traces(client, admin_headers):
    tag = uuid.uuid4().hex[:8]
    _, user_headers = _register(client)
    _upload(client, user_headers, f"q-{tag}.txt", f"The {tag} orchid blooms in June. " * 5)
    result = _ask(client, user_headers, f"When does the {tag} orchid bloom?")
    trace_id = result["trace_id"]

    traces = client.get("/api/admin/traces?limit=500", headers=admin_headers).json()
    assert all(t["id"] != trace_id for t in traces)
    assert all(tag not in t["query"] for t in traces)
    assert client.get(f"/api/admin/traces/{trace_id}",
                      headers=admin_headers).status_code == 404
    gaps = client.get("/api/admin/unanswered", headers=admin_headers).json()["gaps"]
    assert all(tag not in g["question"] for g in gaps)
    # Admin cannot rate (or probe) another user's answer either.
    assert client.post("/api/chat/feedback", headers=admin_headers,
                       json={"trace_id": trace_id, "rating": "up"}).status_code == 404
    # The admin's OWN traces remain visible.
    own = _ask(client, admin_headers, f"Admin own {tag} question about orchids?")
    traces = client.get("/api/admin/traces?limit=500", headers=admin_headers).json()
    assert any(t["id"] == own["trace_id"] for t in traces)
    assert client.get(f"/api/admin/traces/{own['trace_id']}",
                      headers=admin_headers).status_code == 200


def test_admin_stats_aggregate_only_and_audit_redacted(client, admin_headers):
    tag = uuid.uuid4().hex[:8]
    _, user_headers = _register(client)
    before = client.get("/api/admin/stats", headers=admin_headers).json()
    doc = _upload(client, user_headers, f"diary-{tag}.txt", f"Private {tag} pages. " * 5)
    after = client.get("/api/admin/stats", headers=admin_headers).json()
    assert after["private_documents"] == before["private_documents"] + 1
    assert after["private_storage_bytes"] >= before["private_storage_bytes"] + doc["file_size"]
    assert after["shared_documents"] == before["shared_documents"]
    # Audit shows the upload happened, never the private filename.
    rows = client.get("/api/admin/audit?action=document.upload&limit=500",
                      headers=admin_headers).json()
    mine = [r for r in rows if r["target_id"] == str(doc["id"])]
    assert mine and all(tag not in r["details"] for r in mine)
    assert all("hidden" in r["details"] for r in mine)


def test_shared_document_still_fully_admin_visible(client, admin_headers):
    tag = uuid.uuid4().hex[:8]
    doc = _upload(client, admin_headers, f"shared-{tag}.txt",
                  f"The shared {tag} handbook is public inside the company. " * 5)
    assert doc["owner_id"] is None
    assert doc["id"] in [d["id"] for d in
                         client.get("/api/documents", headers=admin_headers).json()]
    detail = client.get(f"/api/documents/{doc['id']}/detail", headers=admin_headers)
    assert detail.status_code == 200 and detail.json()["chunks"]
    result = _ask(client, admin_headers, f"What does the shared {tag} handbook say?")
    assert any(c["document_id"] == doc["id"] for c in result["citations"])
