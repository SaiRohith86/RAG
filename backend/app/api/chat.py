"""Chat: conversations per user, streaming (SSE) and non-streaming answers with citations."""
import json
import logging
import time
import uuid
from datetime import datetime
from typing import Dict, List, Literal, Optional

from fastapi import APIRouter, Depends, HTTPException, Query
from fastapi.responses import StreamingResponse
from pydantic import BaseModel, Field
from sqlmodel import Session, select

from backend.app.config import get_settings
from backend.app.database import get_engine, get_session
from backend.app.deps import chat_rate_limit, get_current_user
from backend.app.models import Conversation, Feedback, Message, Trace, User, utcnow
from backend.app.services import rag
from backend.app.services.audit import record_audit
from backend.app.services.embeddings import DEMO_SHUTDOWN_MESSAGE, ProviderError

log = logging.getLogger(__name__)
router = APIRouter(prefix="/chat", tags=["chat"])


class ChatIn(BaseModel):
    message: str = Field(min_length=1, max_length=4000)
    conversation_id: Optional[int] = None


class MessageOut(BaseModel):
    id: int
    role: str
    content: str
    trace_id: Optional[str]
    citations: list
    feedback: Optional[str] = None  # requesting user's rating: "up" | "down"
    created_at: datetime


class ConversationOut(BaseModel):
    id: int
    title: str
    created_at: datetime
    updated_at: datetime


class ConversationDetail(ConversationOut):
    messages: List[MessageOut]


def _msg_out(m: Message, feedback: Optional[str] = None) -> MessageOut:
    return MessageOut(id=m.id, role=m.role, content=m.content, trace_id=m.trace_id,
                      citations=json.loads(m.citations_json) if m.citations_json else [],
                      feedback=feedback, created_at=m.created_at)


def _get_conversation(session: Session, user: User, conversation_id: Optional[int], first_message: str) -> Conversation:
    if conversation_id:
        conv = session.get(Conversation, conversation_id)
        if not conv or conv.user_id != user.id:
            raise HTTPException(status_code=404, detail="Conversation not found")
        return conv
    title = first_message.strip().replace("\n", " ")
    conv = Conversation(user_id=user.id, title=(title[:60] + "…") if len(title) > 60 else title)
    session.add(conv)
    session.commit()
    session.refresh(conv)
    return conv


def _history(session: Session, conv: Conversation) -> List[Dict[str, str]]:
    msgs = session.exec(select(Message).where(Message.conversation_id == conv.id).order_by(Message.id)).all()
    return [{"role": m.role, "content": m.content} for m in msgs]


def _save_turn(conv_id: int, question: str, answer: str, trace_id: str, citations: list) -> None:
    with Session(get_engine()) as session:
        session.add(Message(conversation_id=conv_id, role="user", content=question))
        session.add(Message(conversation_id=conv_id, role="assistant", content=answer, trace_id=trace_id,
                            citations_json=json.dumps(citations)))
        conv = session.get(Conversation, conv_id)
        if conv:
            conv.updated_at = utcnow()
            session.add(conv)
        session.commit()


@router.get("/conversations", response_model=List[ConversationOut])
def list_conversations(limit: int = Query(default=50, ge=1, le=100),
                       offset: int = Query(default=0, ge=0),
                       user: User = Depends(get_current_user),
                       session: Session = Depends(get_session)):
    """Newest-first page of the user's conversations.

    Paginated so chat history stays fast as it grows: the sidebar loads
    the first page and fetches older pages on demand ("load more").
    Response shape is unchanged (a plain list), so older clients that
    pass no parameters simply get the newest 50.
    """
    rows = session.exec(select(Conversation).where(Conversation.user_id == user.id)
                        .order_by(Conversation.updated_at.desc(), Conversation.id.desc())
                        .limit(limit).offset(offset)).all()
    return [ConversationOut(**c.model_dump()) for c in rows]


@router.get("/conversations/{conversation_id}", response_model=ConversationDetail)
def get_conversation(conversation_id: int, user: User = Depends(get_current_user),
                     session: Session = Depends(get_session)):
    conv = session.get(Conversation, conversation_id)
    if not conv or conv.user_id != user.id:
        raise HTTPException(status_code=404, detail="Conversation not found")
    msgs = session.exec(select(Message).where(Message.conversation_id == conv.id).order_by(Message.id)).all()
    # Only this conversation's ratings — not every Feedback row the user
    # has ever left (that made opening history slower as feedback grew).
    trace_ids = [m.trace_id for m in msgs if m.trace_id]
    ratings = {}
    if trace_ids:
        ratings = {f.trace_id: f.rating for f in session.exec(
            select(Feedback).where(Feedback.user_id == user.id,
                                   Feedback.trace_id.in_(trace_ids))).all()}
    return ConversationDetail(**conv.model_dump(),
                              messages=[_msg_out(m, ratings.get(m.trace_id)) for m in msgs])


@router.delete("/conversations/{conversation_id}", status_code=204)
def delete_conversation(conversation_id: int, user: User = Depends(get_current_user),
                        session: Session = Depends(get_session)):
    conv = session.get(Conversation, conversation_id)
    if not conv or conv.user_id != user.id:
        raise HTTPException(status_code=404, detail="Conversation not found")
    session.delete(conv)
    session.commit()


def _check_demo_open() -> None:
    """Manual kill switch (DEMO_SHUTDOWN=true): no chat, clear message.

    Checked before any conversation/message is created, so a shut-down
    attempt never leaves partial history behind.
    """
    if get_settings().DEMO_SHUTDOWN:
        from backend.app.services.alerts import notify_owner

        notify_owner("demo_shutdown", "Chat blocked: DEMO_SHUTDOWN is on.")
        raise HTTPException(status_code=503, detail=DEMO_SHUTDOWN_MESSAGE)


@router.post("")
def chat(body: ChatIn, user: User = Depends(chat_rate_limit), session: Session = Depends(get_session)):
    """Non-streaming answer (includes evaluation + self-correction before returning)."""
    _check_demo_open()
    conv = _get_conversation(session, user, body.conversation_id, body.message)
    history = _history(session, conv)
    try:
        result = rag.answer_question(session, body.message, history, user_id=user.id, user=user)
    except ProviderError as exc:
        raise HTTPException(status_code=503, detail=str(exc))
    _save_turn(conv.id, body.message, result["answer"], result["trace_id"], result["citations"])
    return {**result, "conversation_id": conv.id}


def _sse(event: str, data) -> str:
    return f"event: {event}\ndata: {json.dumps(data, ensure_ascii=False)}\n\n"


@router.post("/stream")
def chat_stream(body: ChatIn, user: User = Depends(chat_rate_limit), session: Session = Depends(get_session)):
    """Server-Sent Events: `meta` (citations), many `token`, then `done` (or `error`)."""
    _check_demo_open()
    conv = _get_conversation(session, user, body.conversation_id, body.message)
    history = _history(session, conv)
    conv_id, user_id, question, chat_user = conv.id, user.id, body.message, user

    def events():
        start = time.perf_counter()
        trace_id = str(uuid.uuid4())
        yield _sse("stage", {"stage": "searching"})
        try:
            with Session(get_engine()) as s2:
                prep = rag.prepare(s2, question, history, user=chat_user)
        except ProviderError as exc:
            yield _sse("error", {"detail": str(exc)})
            return
        citations = [c.to_dict() for c in prep.citations]
        yield _sse("stage", {"stage": "reranking"})
        yield _sse("meta", {"conversation_id": conv_id, "trace_id": trace_id,
                            "rewritten_query": prep.rewritten, "citations": citations})
        parts: List[str] = []
        yield _sse("stage", {"stage": "writing"})
        try:
            for token in rag.stream_answer(prep):
                parts.append(token)
                yield _sse("token", {"text": token})
        except ProviderError as exc:
            yield _sse("error", {"detail": str(exc)})
            return
        answer = "".join(parts).strip()
        latency = int((time.perf_counter() - start) * 1000)
        rag.save_trace(trace_id, user_id, prep, answer, 0, latency)
        _save_turn(conv_id, question, answer, trace_id, citations)
        rag.evaluate_trace_async(trace_id, question, answer, [c.text for c in prep.retrieval.final])
        yield _sse("done", {"trace_id": trace_id, "latency_ms": latency})

    return StreamingResponse(events(), media_type="text/event-stream",
                             headers={"Cache-Control": "no-cache", "X-Accel-Buffering": "no"})


class FeedbackIn(BaseModel):
    trace_id: str
    rating: Literal["up", "down"]
    reason: Optional[str] = Field(default=None, max_length=1000)


@router.post("/feedback")
def submit_feedback(body: FeedbackIn, user: User = Depends(get_current_user),
                    session: Session = Depends(get_session)):
    """Thumbs up/down on an answer; re-rating updates the same row."""
    trace = session.get(Trace, body.trace_id)
    if not trace or trace.user_id != user.id:
        raise HTTPException(status_code=404, detail="Answer not found")
    row = session.exec(select(Feedback).where(Feedback.user_id == user.id,
                                              Feedback.trace_id == body.trace_id)).first()
    if row:
        row.rating = body.rating
        row.reason = body.reason
        row.updated_at = utcnow()
    else:
        row = Feedback(user_id=user.id, trace_id=body.trace_id, rating=body.rating, reason=body.reason)
    session.add(row)
    session.commit()
    record_audit(session, user, "feedback.submit", "trace", body.trace_id, f"rating={body.rating}")
    return {"trace_id": body.trace_id, "rating": body.rating}
