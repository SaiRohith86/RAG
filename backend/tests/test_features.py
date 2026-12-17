"""Features: feedback, knowledge gaps, golden set, pipeline, audit, ACL."""
import json
import sys
import uuid
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[2] / "scripts"))
from run_golden import check_question, summarize  # noqa: E402

from backend.tests.conftest import login  # noqa: E402


def _upload(client, headers, name, text):
    r = client.post("/api/documents", headers=headers,
                    files={"files": (name, text.encode())})
    assert r.status_code == 202, r.text
    return r.json()[0]


def _register(client):
    email = f"user-{uuid.uuid4().hex[:8]}@example.com"
    r = client.post("/api/auth/register",
                    json={"email": email, "password": "UserPass123!", "full_name": "Test User"})
    assert r.status_code == 201, r.text
    return email, {"Authorization": f"Bearer {r.json()['access_token']}"}, r.json()["user"]["id"]


def _ask(client, headers, question):
    r = client.post("/api/chat", headers=headers, json={"message": question})
    assert r.status_code == 200, r.text
    return r.json()


def test_feedback_submit_update_and_stats(client, admin_headers):
    tag = uuid.uuid4().hex[:8]
    _upload(client, admin_headers, f"fb-{tag}.txt",
            f"The Zorblax {tag} reactor produces forty gigawatts of power. " * 5)
    result = _ask(client, admin_headers, f"How much power does the Zorblax {tag} reactor produce?")
    trace_id = result["trace_id"]

    r = client.post("/api/chat/feedback", headers=admin_headers,
                    json={"trace_id": trace_id, "rating": "down", "reason": "too vague"})
    assert r.status_code == 200, r.text
    # Re-rating updates the same row instead of duplicating.
    r = client.post("/api/chat/feedback", headers=admin_headers,
                    json={"trace_id": trace_id, "rating": "up"})
    assert r.status_code == 200

    stats = client.get("/api/admin/stats", headers=admin_headers).json()
    assert stats["feedback_up"] >= 1
    assert stats["satisfaction_pct"] is not None

    detail = client.get(f"/api/admin/traces/{trace_id}", headers=admin_headers).json()
    assert detail["feedback"]["up"] == 1 and detail["feedback"]["down"] == 0

    # Another user cannot rate someone else's answer.
    _, other_headers, _ = _register(client)
    r = client.post("/api/chat/feedback", headers=other_headers,
                    json={"trace_id": trace_id, "rating": "up"})
    assert r.status_code == 404


def test_unanswered_knowledge_gaps(client, admin_headers):
    tag = uuid.uuid4().hex[:8]
    q = f"What is the {tag} quuxleberry harvest schedule?"
    _ask(client, admin_headers, q)
    _ask(client, admin_headers, q)
    r = client.get("/api/admin/unanswered", headers=admin_headers)
    assert r.status_code == 200, r.text
    gaps = [g for g in r.json()["gaps"] if tag in g["question"]]
    assert gaps and gaps[0]["count"] >= 2
    assert gaps[0]["reasons"]


def test_pipeline_captured_on_trace(client, admin_headers):
    tag = uuid.uuid4().hex[:8]
    _upload(client, admin_headers, f"pipe-{tag}.txt",
            f"The Wimblet {tag} engine spins at nine thousand revolutions. " * 5)
    result = _ask(client, admin_headers, f"How fast does the Wimblet {tag} engine spin?")
    detail = client.get(f"/api/admin/traces/{result['trace_id']}", headers=admin_headers).json()
    pipeline = detail["pipeline"]
    assert pipeline is not None
    for stage in ("vector", "bm25", "fusion", "rerank", "final"):
        assert stage in pipeline
        assert "latency_ms" in pipeline[stage] and "hits" in pipeline[stage]
    assert pipeline["final"]["hits"]


def test_audit_log_records_actions(client, admin_headers):
    tag = uuid.uuid4().hex[:8]
    doc = _upload(client, admin_headers, f"audit-{tag}.txt", f"Audit trail {tag} content. " * 5)
    client.post(f"/api/documents/{doc['id']}/reindex", headers=admin_headers)
    login(client)  # auth.login
    r = client.get("/api/admin/audit?action=document.upload", headers=admin_headers)
    assert r.status_code == 200, r.text
    assert any(str(doc["id"]) == row["target_id"] for row in r.json())
    actions = {row["action"] for row in client.get("/api/admin/audit", headers=admin_headers).json()}
    assert "auth.login" in actions and "document.reindex" in actions
    # Non-admins cannot read the audit log.
    _, user_headers, _ = _register(client)
    assert client.get("/api/admin/audit", headers=user_headers).status_code == 403


def test_document_acl_blocks_regular_user(client, admin_headers):
    tag = uuid.uuid4().hex[:8]
    secret = _upload(client, admin_headers, f"secret-{tag}.txt",
                     f"The classified {tag} vault code is ZEBRA-{tag}. " * 5)
    r = client.patch(f"/api/documents/{secret['id']}/visibility", headers=admin_headers,
                     json={"visibility": "admin_only"})
    assert r.status_code == 200 and r.json()["visibility"] == "admin_only"

    _, user_headers, user_id = _register(client)
    # Not listed, not fetchable, not retrievable/cited for a regular user.
    listed = client.get("/api/documents", headers=user_headers).json()
    assert secret["id"] not in [d["id"] for d in listed]
    assert client.get(f"/api/documents/{secret['id']}", headers=user_headers).status_code == 404
    result = _ask(client, user_headers, f"What is the classified {tag} vault code?")
    assert all(c["document_id"] != secret["id"] for c in result["citations"])
    assert f"ZEBRA-{tag}" not in result["answer"]

    # Admin still retrieves it.
    result = _ask(client, admin_headers, f"What is the classified {tag} vault code?")
    assert any(c["document_id"] == secret["id"] for c in result["citations"])

    # Restricted list: explicitly allowed user gains access.
    client.patch(f"/api/documents/{secret['id']}/visibility", headers=admin_headers,
                 json={"visibility": "restricted", "allowed_user_ids": [user_id]})
    listed = client.get("/api/documents", headers=user_headers).json()
    assert secret["id"] in [d["id"] for d in listed]
    result = _ask(client, user_headers, f"What is the classified {tag} vault code?")
    assert any(c["document_id"] == secret["id"] for c in result["citations"])


def test_golden_runner_logic():
    item = {"question": "When was Tesla incorporated?",
            "expected_sources": ["Tesla.txt"], "expected_keywords": ["2003"]}
    ok = check_question(item, {"answer": "In 2003 [1]",
                               "citations": [{"document_name": "Tesla.txt", "snippet": "July 2003"}],
                               "scores": {"faithfulness": 0.9, "answer_relevancy": 0.8}})
    assert ok["passed"]
    bad = check_question(item, {"answer": "Unknown", "citations": [], "scores": None})
    assert not bad["passed"] and not bad["source_ok"]
    summary = summarize([ok, bad], 0.8)
    assert summary["pass_rate"] == 0.5 and summary["avg_faithfulness"] == 0.9
    # The shipped golden file is valid and covers the sample docs.
    spec = json.loads((Path(__file__).resolve().parents[2] / "eval" / "golden.json")
                      .read_text(encoding="utf-8"))
    assert len(spec["questions"]) >= 10


def test_document_detail_and_times_cited(client, admin_headers):
    tag = uuid.uuid4().hex[:8]
    doc = _upload(client, admin_headers, f"detail-{tag}.txt",
                  f"The Prillium {tag} alloy melts at nine hundred degrees. " * 5)
    _ask(client, admin_headers, f"At what temperature does Prillium {tag} alloy melt?")
    r = client.get(f"/api/documents/{doc['id']}/detail", headers=admin_headers)
    assert r.status_code == 200, r.text
    body = r.json()
    assert body["chunks"] and body["times_cited"] >= 1
    _, user_headers, _ = _register(client)
    assert client.get(f"/api/documents/{doc['id']}/detail", headers=user_headers).status_code == 403


def test_visibility_validation(client, admin_headers):
    tag = uuid.uuid4().hex[:8]
    doc = _upload(client, admin_headers, f"vis-{tag}.txt", f"Visibility {tag} sample text. " * 5)
    r = client.patch(f"/api/documents/{doc['id']}/visibility", headers=admin_headers,
                     json={"visibility": "everybody"})
    assert r.status_code == 422
    _, user_headers, _ = _register(client)
    r = client.patch(f"/api/documents/{doc['id']}/visibility", headers=user_headers,
                     json={"visibility": "all"})
    assert r.status_code == 403


def test_feedback_validation_and_audit(client, admin_headers):
    tag = uuid.uuid4().hex[:8]
    _upload(client, admin_headers, f"fba-{tag}.txt", f"The Quorvane {tag} bell rings at dawn. " * 5)
    result = _ask(client, admin_headers, f"When does the Quorvane {tag} bell ring?")
    r = client.post("/api/chat/feedback", headers=admin_headers,
                    json={"trace_id": result["trace_id"], "rating": "meh"})
    assert r.status_code == 422
    client.post("/api/chat/feedback", headers=admin_headers,
                json={"trace_id": result["trace_id"], "rating": "down", "reason": "wrong time"})
    rows = client.get("/api/admin/audit?action=feedback.submit", headers=admin_headers).json()
    assert any(row["target_id"] == result["trace_id"] for row in rows)


def test_unanswered_low_retrieval_score_unit():
    from backend.app.api.admin import _is_unanswered, _normalize_question
    from backend.app.models import Trace

    t = Trace(id="x", query="Q?", generated_answer="Some answer",
              faithfulness_score=0.9, answer_relevancy_score=0.9)
    assert _is_unanswered(t, 3, best_score=0.05) == "low_retrieval_score"
    assert _is_unanswered(t, 3, best_score=0.8) is None
    assert _normalize_question("What  is THIS?!") == "what is this"


def test_golden_summarize_threshold():
    results = [{"passed": True, "scores": {"faithfulness": 1.0, "answer_relevancy": 0.5}},
               {"passed": True, "scores": None}]
    s = summarize(results, 0.8)
    assert s["pass_rate"] == 1.0 and s["avg_answer_relevancy"] == 0.5


def test_acl_default_all_unchanged(client, admin_headers):
    tag = uuid.uuid4().hex[:8]
    doc = _upload(client, admin_headers, f"open-{tag}.txt",
                  f"The public {tag} garden opens every Sunday morning. " * 5)
    assert doc["visibility"] == "all"
    _, user_headers, _ = _register(client)
    result = _ask(client, user_headers, f"When does the public {tag} garden open?")
    assert any(c["document_id"] == doc["id"] for c in result["citations"])
