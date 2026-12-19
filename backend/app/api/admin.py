"""Admin: traces, stats, knowledge gaps, audit log.

Privacy rule: private workspaces are owner-only, admins included. So this
API shows an admin only their OWN traces/questions (plus system traces
with no user), aggregate counts/storage for private documents, and audit
rows with private filenames redacted. Shared-library documents and
account management stay fully admin-visible.
"""
import json
import re
from datetime import datetime
from typing import List, Optional

from fastapi import APIRouter, Depends, HTTPException, Query
from pydantic import BaseModel
from sqlmodel import Session, func, select

from backend.app.database import get_session
from backend.app.deps import require_admin
from backend.app.models import AuditLog, Conversation, Document, Feedback, Trace, TraceChunk, User
from backend.app.services.keyword_search import bm25_service
from backend.app.services.vector_store import get_vector_store

router = APIRouter(prefix="/admin", tags=["admin"])


class TraceSummary(BaseModel):
    id: str
    query: str
    rewritten_query: Optional[str]
    generated_answer: str
    faithfulness_score: Optional[float]
    answer_relevancy_score: Optional[float]
    context_precision_score: Optional[float]
    context_recall_score: Optional[float]
    retry_count: int
    latency_ms: Optional[int]
    model_name: Optional[str]
    user_email: Optional[str]
    timestamp: datetime


class TraceChunkOut(BaseModel):
    chunk_id: str
    document_name: str
    page_number: int
    text: str
    rank_score: float
    is_reranked: bool


class TraceDetail(TraceSummary):
    evaluation_reasoning: Optional[str]
    chunks: List[TraceChunkOut]
    pipeline: Optional[dict] = None
    feedback: Optional[dict] = None  # {up, down, reasons[]} for this answer


def _summary(t: Trace, email: Optional[str]) -> dict:
    return dict(id=t.id, query=t.query, rewritten_query=t.rewritten_query, generated_answer=t.generated_answer,
                faithfulness_score=t.faithfulness_score, answer_relevancy_score=t.answer_relevancy_score,
                context_precision_score=t.context_precision_score, context_recall_score=t.context_recall_score,
                retry_count=t.retry_count, latency_ms=t.latency_ms, model_name=t.model_name, user_email=email,
                timestamp=t.timestamp)


@router.get("/traces", response_model=List[TraceSummary])
def list_traces(limit: int = Query(50, ge=1, le=500), offset: int = Query(0, ge=0),
                admin: User = Depends(require_admin), session: Session = Depends(get_session)):
    # Only the admin's own questions (and user-less system traces): other
    # users' questions/answers are private, even from admins.
    rows = session.exec(
        select(Trace, User.email).join(User, Trace.user_id == User.id, isouter=True)
        .where((Trace.user_id == admin.id) | (Trace.user_id.is_(None)))
        .order_by(Trace.timestamp.desc()).offset(offset).limit(limit)
    ).all()
    return [TraceSummary(**_summary(t, email)) for t, email in rows]


@router.get("/traces/{trace_id}", response_model=TraceDetail)
def get_trace(trace_id: str, admin: User = Depends(require_admin), session: Session = Depends(get_session)):
    t = session.get(Trace, trace_id)
    if not t or (t.user_id is not None and t.user_id != admin.id):
        # 404, not 403: do not confirm another user's trace exists.
        raise HTTPException(status_code=404, detail="Trace not found")
    email = session.get(User, t.user_id).email if t.user_id and session.get(User, t.user_id) else None
    chunks = session.exec(select(TraceChunk).where(TraceChunk.trace_id == t.id)
                          .order_by(TraceChunk.is_reranked.desc(), TraceChunk.rank_score.desc())).all()
    reasoning = t.evaluation_reasoning
    if reasoning:
        try:
            reasoning = json.loads(reasoning).get("reasoning", reasoning)
        except (json.JSONDecodeError, AttributeError):
            pass
    pipeline = None
    if t.pipeline_json:
        try:
            pipeline = json.loads(t.pipeline_json)
        except json.JSONDecodeError:
            pipeline = None
    fb_rows = session.exec(select(Feedback).where(Feedback.trace_id == t.id)).all()
    feedback = {"up": sum(1 for f in fb_rows if f.rating == "up"),
                "down": sum(1 for f in fb_rows if f.rating == "down"),
                "reasons": [f.reason for f in fb_rows if f.reason]}
    return TraceDetail(**_summary(t, email), evaluation_reasoning=reasoning,
                       chunks=[TraceChunkOut(**c.model_dump()) for c in chunks],
                       pipeline=pipeline, feedback=feedback)


@router.get("/stats")
def stats(_: User = Depends(require_admin), session: Session = Depends(get_session)):
    def count(model, *where):
        q = select(func.count()).select_from(model)
        for w in where:
            q = q.where(w)
        return session.exec(q).one()

    avg = session.exec(select(func.avg(Trace.faithfulness_score), func.avg(Trace.answer_relevancy_score),
                              func.avg(Trace.latency_ms))).one()

    def doc_sum(column, *where):
        q = select(func.coalesce(func.sum(column), 0)).select_from(Document)
        for w in where:
            q = q.where(w)
        return int(session.exec(q).one())
    return {
        "users": count(User),
        "documents": count(Document),
        "documents_indexed": count(Document, Document.status == "indexed"),
        "documents_failed": count(Document, Document.status == "failed"),
        "conversations": count(Conversation),
        "queries": count(Trace),
        "avg_faithfulness": round(avg[0], 3) if avg[0] is not None else None,
        "avg_answer_relevancy": round(avg[1], 3) if avg[1] is not None else None,
        "avg_latency_ms": int(avg[2]) if avg[2] is not None else None,
        "feedback_up": count(Feedback, Feedback.rating == "up"),
        "feedback_down": count(Feedback, Feedback.rating == "down"),
        "satisfaction_pct": (round(100 * count(Feedback, Feedback.rating == "up") /
                                   max(1, count(Feedback)), 1) if count(Feedback) else None),
        # Private workspaces: aggregates only, never filenames/content.
        "private_documents": count(Document, Document.owner_id.is_not(None)),
        "shared_documents": count(Document, Document.owner_id.is_(None)),
        "private_storage_bytes": doc_sum(Document.file_size, Document.owner_id.is_not(None)),
        "shared_storage_bytes": doc_sum(Document.file_size, Document.owner_id.is_(None)),
        "private_chunks": doc_sum(Document.chunk_count, Document.owner_id.is_not(None)),
        "bm25_chunks": bm25_service.size,
        "vector_chunks": get_vector_store().count(),
    }


# --- Knowledge gaps: questions the system could not answer well -----------
_ABSTENTION_MARKERS = ("couldn't find", "could not find", "not in the documents",
                       "no information", "does not contain")


def _is_unanswered(t: Trace, chunk_count: int, best_score: Optional[float] = None) -> Optional[str]:
    answer = (t.generated_answer or "").lower()
    if chunk_count == 0:
        return "no_chunks_retrieved"
    if any(m in answer for m in _ABSTENTION_MARKERS):
        return "abstained"
    if t.faithfulness_score is not None and t.faithfulness_score < 0.5:
        return "low_faithfulness"
    if t.answer_relevancy_score is not None and t.answer_relevancy_score < 0.5:
        return "low_relevancy"
    # Weak retrieval: best final chunk barely matched (embedding-rerank scale).
    if best_score is not None and best_score < 0.2:
        return "low_retrieval_score"
    return None


def _normalize_question(q: str) -> str:
    return re.sub(r"\s+", " ", re.sub(r"[^a-z0-9 ]", "", q.lower())).strip()


@router.get("/unanswered")
def unanswered(limit: int = Query(50, ge=1, le=200), scan: int = Query(1000, ge=1, le=5000),
               admin: User = Depends(require_admin), session: Session = Depends(get_session)):
    """Grouped unanswered/low-quality questions = knowledge gaps to fill.

    Scoped to the admin's own questions: other users' questions are
    private, so their gaps cannot be mined here.
    """
    traces = session.exec(
        select(Trace).where((Trace.user_id == admin.id) | (Trace.user_id.is_(None)))
        .order_by(Trace.timestamp.desc()).limit(scan)).all()
    chunk_counts = dict(session.exec(
        select(TraceChunk.trace_id, func.count()).group_by(TraceChunk.trace_id)).all())
    best_scores = dict(session.exec(
        select(TraceChunk.trace_id, func.max(TraceChunk.rank_score))
        .where(TraceChunk.is_reranked).group_by(TraceChunk.trace_id)).all())
    groups: dict = {}
    for t in traces:
        reason = _is_unanswered(t, chunk_counts.get(t.id, 0), best_scores.get(t.id))
        if not reason:
            continue
        key = _normalize_question(t.query)
        g = groups.setdefault(key, {"question": t.query, "count": 0, "reasons": {},
                                    "last_asked": t.timestamp, "example_trace_id": t.id})
        g["count"] += 1
        g["reasons"][reason] = g["reasons"].get(reason, 0) + 1
        if t.timestamp > g["last_asked"]:
            g["last_asked"] = t.timestamp
            g["example_trace_id"] = t.id
    ranked = sorted(groups.values(), key=lambda g: (g["count"], g["last_asked"]), reverse=True)
    return {"scanned": len(traces), "gaps": ranked[:limit]}


# --- Audit log -------------------------------------------------------------
class AuditOut(BaseModel):
    id: int
    user_email: str
    action: str
    target_type: str
    target_id: str
    details: str
    created_at: datetime


@router.get("/audit", response_model=List[AuditOut])
def audit_log(limit: int = Query(100, ge=1, le=500), offset: int = Query(0, ge=0),
              action: Optional[str] = Query(None),
              admin: User = Depends(require_admin), session: Session = Depends(get_session)):
    q = select(AuditLog).order_by(AuditLog.created_at.desc(), AuditLog.id.desc())
    if action:
        q = q.where(AuditLog.action == action)
    rows = session.exec(q.offset(offset).limit(limit)).all()
    out = []
    for r in rows:
        data = r.model_dump()
        # Document actions by non-admins are private-workspace documents
        # (only admins upload shared), and their details carry the
        # filename. Redact it: admins see that an upload happened, not
        # what the file was called.
        if r.action.startswith("document.") and r.user_id != admin.id:
            data["details"] = "private workspace document (filename hidden)"
        out.append(AuditOut(**data))
    return out
