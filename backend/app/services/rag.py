"""The RAG pipeline: history-aware query rewriting -> hybrid retrieval -> grounded answer with
citations -> evaluation -> self-correction (retry with a stricter prompt when faithfulness is low)."""
import json
import logging
import threading
import time
import uuid
from dataclasses import dataclass, field
from typing import Dict, Iterator, List, Optional

from sqlmodel import Session

from backend.app.config import get_settings
from backend.app.database import get_engine
from backend.app.models import Trace, TraceChunk, User
from backend.app.services.evaluation import evaluate_answer
from backend.app.services.llm import get_llm
from backend.app.services.retrieval import RetrievalResult, RetrievedChunk, hybrid_search

log = logging.getLogger(__name__)

REWRITE_SYSTEM = (
    "Rewrite the user's latest question into a standalone search query, using the conversation "
    "for context (resolve pronouns like 'it' or 'they'). Reply with the query only, no explanation."
)

ANSWER_SYSTEM = (
    "You are an enterprise knowledge assistant. Answer the question using ONLY the numbered context "
    "passages. Cite sources inline with their numbers in square brackets, e.g. [1] or [2][3]. "
    "If the context does not contain the answer, say you couldn't find it in the documents. "
    "Be concise and use short paragraphs or bullet points."
)

STRICT_SUFFIX = (
    " IMPORTANT: a previous draft contained claims not supported by the context. Only state facts that "
    "appear explicitly in the passages, and cite every sentence."
)

NO_CONTEXT_ANSWER = "I couldn't find anything about this in the indexed documents."


@dataclass
class Citation:
    index: int
    chunk_id: str
    document_id: int
    document_name: str
    page_number: int
    section_title: Optional[str]
    snippet: str
    score: float

    def to_dict(self) -> dict:
        return self.__dict__.copy()


@dataclass
class PreparedQuery:
    question: str
    rewritten: str
    retrieval: RetrievalResult
    citations: List[Citation] = field(default_factory=list)
    messages: List[Dict[str, str]] = field(default_factory=list)


def rewrite_query(question: str, history: List[Dict[str, str]]) -> str:
    s = get_settings()
    if not s.QUERY_REWRITE or not history:
        return question
    convo = "\n".join(f"{m['role']}: {m['content'][:500]}" for m in history[-s.HISTORY_TURNS:])
    try:
        out = get_llm().chat(
            [{"role": "system", "content": REWRITE_SYSTEM},
             {"role": "user", "content": f"Conversation:\n{convo}\n\nLatest question: {question}"}],
            temperature=0.0,
        )
        out = out.strip().strip('"').splitlines()[0] if out.strip() else ""
        return out or question
    except Exception as exc:
        log.warning("Query rewrite failed, using original question: %s", exc)
        return question


def build_context(chunks: List[RetrievedChunk]) -> str:
    parts = []
    for i, c in enumerate(chunks, start=1):
        parts.append(f"[{i}] ({c.document_name}, page {c.page_number})\n{c.text}")
    return "\n\n".join(parts)


def build_answer_messages(question: str, chunks: List[RetrievedChunk], history: List[Dict[str, str]],
                          strict: bool = False) -> List[Dict[str, str]]:
    s = get_settings()
    msgs = [{"role": "system", "content": ANSWER_SYSTEM + (STRICT_SUFFIX if strict else "")}]
    for m in history[-s.HISTORY_TURNS:]:
        msgs.append({"role": m["role"], "content": m["content"][:2000]})
    msgs.append({"role": "user", "content": f"Context:\n{build_context(chunks)}\n\nQuestion: {question}"})
    return msgs


def prepare(session: Session, question: str, history: List[Dict[str, str]],
            user: Optional[User] = None) -> PreparedQuery:
    rewritten = rewrite_query(question, history)
    retrieval = hybrid_search(session, rewritten, user=user)
    citations = [
        Citation(i, c.chunk_id, c.document_id, c.document_name, c.page_number, c.section_title,
                 c.text[:400], c.score)
        for i, c in enumerate(retrieval.final, start=1)
    ]
    messages = build_answer_messages(question, retrieval.final, history)
    return PreparedQuery(question, rewritten, retrieval, citations, messages)


def save_trace(trace_id: str, user_id: Optional[int], prep: PreparedQuery, answer: str, retry_count: int,
               latency_ms: int, scores: Optional[dict] = None) -> None:
    final_ids = {c.chunk_id for c in prep.retrieval.final}
    with Session(get_engine()) as session:
        trace = Trace(
            id=trace_id, user_id=user_id, query=prep.question,
            rewritten_query=prep.rewritten if prep.rewritten != prep.question else None,
            generated_answer=answer, retry_count=retry_count, latency_ms=latency_ms,
            model_name=get_llm().model,
            pipeline_json=json.dumps(prep.retrieval.pipeline) if prep.retrieval.pipeline else None,
        )
        _apply_scores(trace, scores)
        session.add(trace)
        seen = set()
        for c in prep.retrieval.final + prep.retrieval.candidates:
            if c.chunk_id in seen:
                continue
            seen.add(c.chunk_id)
            final_c = next((f for f in prep.retrieval.final if f.chunk_id == c.chunk_id), c)
            session.add(TraceChunk(
                trace_id=trace_id, chunk_id=c.chunk_id, document_name=c.document_name,
                page_number=c.page_number, text=c.text, rank_score=final_c.score,
                is_reranked=c.chunk_id in final_ids,
            ))
        session.commit()


def _apply_scores(trace: Trace, scores: Optional[dict]) -> None:
    if not scores:
        return
    trace.faithfulness_score = scores.get("faithfulness")
    trace.answer_relevancy_score = scores.get("answer_relevancy")
    trace.context_precision_score = scores.get("context_precision")
    trace.context_recall_score = scores.get("context_recall")
    trace.evaluation_reasoning = json.dumps(scores)


def answer_question(session: Session, question: str, history: List[Dict[str, str]],
                    user_id: Optional[int] = None, user: Optional[User] = None) -> dict:
    """Non-streaming answer with evaluation + self-correction loop."""
    s = get_settings()
    start = time.perf_counter()
    trace_id = str(uuid.uuid4())
    prep = prepare(session, question, history, user=user)
    if not prep.retrieval.final:
        answer, retries, scores = NO_CONTEXT_ANSWER, 0, None
    else:
        llm = get_llm()
        answer = llm.chat(prep.messages)
        retries, scores = 0, None
        contexts = [c.text for c in prep.retrieval.final]
        if s.EVAL_ENABLED:
            scores = evaluate_answer(question, answer, contexts)
            while (s.SELF_CORRECTION and scores and retries < s.MAX_RETRIES
                   and (scores.get("faithfulness") or 0) < s.FAITHFULNESS_THRESHOLD):
                retries += 1
                log.info("Low faithfulness (%.2f), retrying with strict prompt", scores["faithfulness"])
                answer = llm.chat(build_answer_messages(question, prep.retrieval.final, history, strict=True))
                scores = evaluate_answer(question, answer, contexts)
    latency = int((time.perf_counter() - start) * 1000)
    save_trace(trace_id, user_id, prep, answer, retries, latency, scores)
    return {"trace_id": trace_id, "answer": answer, "rewritten_query": prep.rewritten,
            "citations": [c.to_dict() for c in prep.citations], "retry_count": retries, "scores": scores}


def evaluate_trace_async(trace_id: str, question: str, answer: str, contexts: List[str]) -> None:
    if not get_settings().EVAL_ENABLED or not contexts:
        return

    def _run() -> None:
        scores = evaluate_answer(question, answer, contexts)
        if not scores:
            return
        with Session(get_engine()) as session:
            trace = session.get(Trace, trace_id)
            if trace:
                _apply_scores(trace, scores)
                session.add(trace)
                session.commit()

    threading.Thread(target=_run, daemon=True, name="eval").start()


def stream_answer(prep: PreparedQuery) -> Iterator[str]:
    if not prep.retrieval.final:
        yield NO_CONTEXT_ANSWER
        return
    yield from get_llm().stream(prep.messages)
