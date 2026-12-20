"""End-to-end: upload -> ingest -> hybrid retrieval -> cited answer (fake LLM + fake embeddings)."""
import json

DOC = (
    "Northwind Traders Employee Handbook\n\n"
    "Remote work policy: employees may work remotely up to three days per week with manager approval.\n\n"
    "Annual leave: every full-time employee receives 24 days of paid annual leave per calendar year.\n\n"
    "Expense claims must be submitted within 30 days through the finance portal with receipts attached.\n\n"
    + "General filler paragraph about company culture and values. " * 40
)


def _upload(client, headers, name="handbook.txt", body=DOC):
    r = client.post("/api/documents", files={"files": (name, body.encode(), "text/plain")}, headers=headers)
    assert r.status_code == 202, r.text
    doc_id = r.json()[0]["id"]
    doc = client.get(f"/api/documents/{doc_id}", headers=headers).json()
    assert doc["status"] == "indexed", doc
    assert doc["chunk_count"] >= 1
    return doc_id


def test_chat_returns_cited_answer(client, admin_headers):
    _upload(client, admin_headers)
    r = client.post("/api/chat", json={"message": "How many days of annual leave do employees get?"},
                    headers=admin_headers)
    assert r.status_code == 200, r.text
    body = r.json()
    assert body["citations"], "expected at least one citation"
    top = body["citations"][0]
    assert top["document_name"] == "handbook.txt" and top["page_number"] == 1
    assert any("24 days" in c["snippet"] for c in body["citations"])
    assert "[1]" in body["answer"]
    assert body["scores"]["faithfulness"] == 0.9

    # conversation persisted with both turns
    conv = client.get(f"/api/chat/conversations/{body['conversation_id']}", headers=admin_headers).json()
    assert [m["role"] for m in conv["messages"]] == ["user", "assistant"]
    assert conv["messages"][1]["citations"]

    # trace visible to admin with chunks + scores
    trace = client.get(f"/api/admin/traces/{body['trace_id']}", headers=admin_headers).json()
    assert trace["faithfulness_score"] == 0.9
    assert any(c["is_reranked"] for c in trace["chunks"])
    stats = client.get("/api/admin/stats", headers=admin_headers).json()
    assert stats["queries"] >= 1 and stats["documents_indexed"] >= 1


def test_streaming_chat_sse(client, admin_headers):
    with client.stream("POST", "/api/chat/stream", json={"message": "What is the remote work policy?"},
                       headers=admin_headers) as r:
        assert r.status_code == 200
        raw = "".join(r.iter_text())
    events = []
    for block in raw.strip().split("\n\n"):
        lines = block.split("\n")
        events.append((lines[0][len("event: "):], json.loads(lines[1][len("data: "):])))
    kinds = [e for e, _ in events]
    assert kinds[0] == "stage" and "meta" in kinds and kinds[-1] == "done" and "token" in kinds
    meta = next(d for e, d in events if e == "meta")
    assert meta["citations"] and meta["citations"][0]["document_name"]
    text = "".join(d["text"] for e, d in events if e == "token")
    assert text.strip()

    # follow-up in the same conversation uses history
    r2 = client.post("/api/chat", json={"message": "And how many days per week?",
                                        "conversation_id": meta["conversation_id"]}, headers=admin_headers)
    assert r2.status_code == 200
    conv = client.get(f"/api/chat/conversations/{meta['conversation_id']}", headers=admin_headers).json()
    assert len(conv["messages"]) == 4


def test_users_cannot_read_others_conversations(client, admin_headers):
    r = client.post("/api/chat", json={"message": "expense claims deadline?"}, headers=admin_headers)
    conv_id = r.json()["conversation_id"]
    client.post("/api/auth/register", json={"email": "other@example.com", "password": "Password123"})
    from backend.tests.conftest import login

    other = login(client, "other@example.com", "Password123")
    assert client.get(f"/api/chat/conversations/{conv_id}", headers=other).status_code == 404


def test_no_documents_answer_is_honest(client, admin_headers, monkeypatch):
    from backend.app.services import rag
    from backend.app.services.retrieval import RetrievalResult

    monkeypatch.setattr(rag, "hybrid_search", lambda session, q, user=None: RetrievalResult([], []))
    r = client.post("/api/chat", json={"message": "Who won the 1998 world cup?"}, headers=admin_headers)
    assert r.json()["answer"] == rag.NO_CONTEXT_ANSWER
    assert r.json()["citations"] == []


def test_self_correction_retries_on_low_faithfulness(client, admin_headers, monkeypatch):
    from backend.app.services import rag

    calls = {"n": 0}

    def fake_eval(question, answer, contexts):
        calls["n"] += 1
        f = 0.2 if calls["n"] == 1 else 0.95
        return {"faithfulness": f, "answer_relevancy": 0.9, "context_precision": 0.9, "context_recall": 0.9,
                "reasoning": "test"}

    monkeypatch.setattr(rag, "evaluate_answer", fake_eval)
    r = client.post("/api/chat", json={"message": "annual leave days?"}, headers=admin_headers)
    assert r.json()["retry_count"] == 1
    assert r.json()["scores"]["faithfulness"] == 0.95


def test_provider_down_gives_503_not_crash(client, admin_headers, monkeypatch):
    from backend.app.services import llm as llm_mod
    from backend.app.services.embeddings import ProviderError

    class DownLLM(llm_mod.FakeLLM):
        def chat(self, messages, temperature=None):
            raise ProviderError("Cannot reach Ollama at http://localhost:11434. Is Ollama running?")

    monkeypatch.setattr(llm_mod, "_provider", DownLLM())
    r = client.post("/api/chat", json={"message": "annual leave?"}, headers=admin_headers)
    assert r.status_code == 503
    assert "Ollama" in r.json()["detail"]


def _seed_conversations(titles, email="admin@example.com"):
    """Insert conversations for a user, oldest first in `titles`."""
    from datetime import timedelta

    from sqlmodel import Session, select

    from backend.app.database import get_engine
    from backend.app.models import Conversation, User, utcnow

    base = utcnow() - timedelta(days=30)
    ids = []
    with Session(get_engine()) as session:
        admin = session.exec(select(User).where(User.email == email)).one()
        for i, title in enumerate(titles):
            conv = Conversation(user_id=admin.id, title=title,
                                created_at=base + timedelta(minutes=i),
                                updated_at=base + timedelta(minutes=i))
            session.add(conv)
            session.commit()
            session.refresh(conv)
            ids.append(conv.id)
    return ids


def test_conversation_list_pagination(client, admin_headers):
    # Fresh user so earlier tests' conversations cannot pollute the pages.
    from backend.tests.conftest import login

    client.post("/api/auth/register",
                json={"email": "pager@example.com", "password": "Password123"})
    admin_headers = login(client, "pager@example.com", "Password123")
    titles = [f"pagination probe {i}" for i in range(5)]
    _seed_conversations(titles, email="pager@example.com")
    # Newest first, page by page; pages must not overlap or skip.
    page1 = client.get("/api/chat/conversations?limit=2&offset=0", headers=admin_headers).json()
    page2 = client.get("/api/chat/conversations?limit=2&offset=2", headers=admin_headers).json()
    assert [c["title"] for c in page1] == ["pagination probe 4", "pagination probe 3"]
    assert [c["title"] for c in page2] == ["pagination probe 2", "pagination probe 1"]
    # No parameters: same list shape as before (backward compatible).
    default = client.get("/api/chat/conversations", headers=admin_headers)
    assert default.status_code == 200 and isinstance(default.json(), list)
    assert default.json()[0]["title"] == "pagination probe 4"
    # Bounds are enforced, not silently ignored.
    assert client.get("/api/chat/conversations?limit=0", headers=admin_headers).status_code == 422
    assert client.get("/api/chat/conversations?limit=101", headers=admin_headers).status_code == 422
    assert client.get("/api/chat/conversations?offset=-1", headers=admin_headers).status_code == 422


def test_conversation_feedback_scoped_to_conversation(client, admin_headers):
    """Opening a conversation returns only its own messages' ratings."""
    from sqlmodel import Session, select

    from backend.app.database import get_engine
    from backend.app.models import Feedback, Message, Trace, User
    from backend.tests.conftest import login

    client.post("/api/auth/register",
                json={"email": "rater@example.com", "password": "Password123"})
    admin_headers = login(client, "rater@example.com", "Password123")
    conv_a, conv_b = _seed_conversations(["feedback scope A", "feedback scope B"],
                                         email="rater@example.com")
    with Session(get_engine()) as session:
        admin = session.exec(select(User).where(User.email == "rater@example.com")).one()
        for conv_id, trace_id, rating in [(conv_a, "trace-scope-a", "up"),
                                          (conv_b, "trace-scope-b", "down")]:
            session.add(Trace(id=trace_id, user_id=admin.id, query="q", generated_answer="a"))
            session.flush()  # feedback.trace_id is a FK: trace row first
            session.add(Message(conversation_id=conv_id, role="assistant",
                                content="answer", trace_id=trace_id))
            session.add(Feedback(user_id=admin.id, trace_id=trace_id, rating=rating))
        session.commit()

    detail = client.get(f"/api/chat/conversations/{conv_a}", headers=admin_headers).json()
    assert [(m["trace_id"], m["feedback"]) for m in detail["messages"]] == [("trace-scope-a", "up")]
    detail_b = client.get(f"/api/chat/conversations/{conv_b}", headers=admin_headers).json()
    assert [(m["trace_id"], m["feedback"]) for m in detail_b["messages"]] == [("trace-scope-b", "down")]
