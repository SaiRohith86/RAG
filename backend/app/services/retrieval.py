"""Hybrid retrieval: vector search + BM25, fused with RRF, then reranked.

Also captures a bounded per-stage pipeline summary (hits, scores, latency)
for the admin trace view, and enforces document-level access control for
the requesting user: restricted chunks never enter the candidate pool.
"""
import logging
import time
from dataclasses import dataclass, field
from typing import Dict, List, Optional

from sqlmodel import Session, select

from backend.app.config import get_settings
from backend.app.models import Chunk, Document, User
from backend.app.services.access import can_access
from backend.app.services.embeddings import get_embedding_provider
from backend.app.services.fusion import reciprocal_rank_fusion
from backend.app.services.keyword_search import bm25_service
from backend.app.services.rerank import rerank
from backend.app.services.vector_store import get_vector_store

log = logging.getLogger(__name__)

# Cap what we persist per stage so Trace.pipeline_json stays small.
_PIPELINE_STAGE_CAP = 20


@dataclass
class RetrievedChunk:
    chunk_id: str
    document_id: int
    document_name: str
    page_number: int
    section_title: str | None
    text: str
    score: float
    is_reranked: bool = False


@dataclass
class RetrievalResult:
    final: List[RetrievedChunk]
    candidates: List[RetrievedChunk]
    pipeline: dict = field(default_factory=dict)


def _stage(hits, latency_ms: float) -> dict:
    return {
        "latency_ms": round(latency_ms, 1),
        "hits": [{"chunk_id": cid, "score": round(float(sc), 6)}
                 for cid, sc in hits[:_PIPELINE_STAGE_CAP]],
    }


def hybrid_search(session: Session, query: str, user: Optional[User] = None) -> RetrievalResult:
    s = get_settings()
    store = get_vector_store()
    # Non-admins: over-fetch so hits filtered out below (other users'
    # private workspace docs, ACL-restricted shared docs) don't starve
    # the pool of accessible chunks. Both vector and BM25 hits are
    # filtered by can_access before reranking/citation.
    restricted = user is not None and user.role != "admin"
    fetch_vector = max(s.TOP_K_VECTOR * 5, 100) if restricted else s.TOP_K_VECTOR
    fetch_keyword = max(s.TOP_K_KEYWORD * 5, 100) if restricted else s.TOP_K_KEYWORD

    t0 = time.perf_counter()
    q_emb = get_embedding_provider().embed_query(query)
    vector_hits = store.query(q_emb, fetch_vector)
    t_vector = (time.perf_counter() - t0) * 1000

    t0 = time.perf_counter()
    keyword_hits = bm25_service.search(query, fetch_keyword)
    t_keyword = (time.perf_counter() - t0) * 1000

    t0 = time.perf_counter()
    fused = reciprocal_rank_fusion([[c for c, _ in vector_hits], [c for c, _ in keyword_hits]], k=s.RRF_K)
    t_fusion = (time.perf_counter() - t0) * 1000

    pipeline = {
        "vector": _stage(vector_hits, t_vector),
        "bm25": _stage(keyword_hits, t_keyword),
        "fusion": _stage(fused, t_fusion),
        "rerank": {"latency_ms": 0.0, "hits": []},
        "final": {"latency_ms": 0.0, "hits": []},
    }
    if not fused:
        return RetrievalResult([], [], pipeline)
    pool_ids = [cid for cid, _ in fused[: max(s.TOP_K_FINAL * 4, 20)]] if not restricted \
        else [cid for cid, _ in fused]

    rows = session.exec(
        select(Chunk, Document)
        .join(Document)
        .where(Chunk.id.in_(pool_ids), Document.status == "indexed")
    ).all()
    by_id: Dict[str, RetrievedChunk] = {
        ch.id: RetrievedChunk(ch.id, ch.document_id, doc.filename, ch.page_number,
                              ch.section_title, ch.text, 0.0)
        for ch, doc in rows if can_access(user, doc)
    }
    if restricted:
        # The persisted pipeline summary must not leak even chunk ids of
        # other users' private (or ACL-restricted) documents.
        for stage in ("vector", "bm25", "fusion"):
            pipeline[stage]["hits"] = [h for h in pipeline[stage]["hits"]
                                       if h["chunk_id"] in by_id]
    fused_score = dict(fused)
    candidates = [by_id[c] for c in pool_ids if c in by_id][: max(s.TOP_K_FINAL * 4, 20)]
    for c in candidates:
        c.score = round(fused_score[c.chunk_id], 6)

    t0 = time.perf_counter()
    embs = store.get_embeddings([c.chunk_id for c in candidates])
    scores = rerank(query, [c.text for c in candidates], [embs.get(c.chunk_id) for c in candidates])
    if scores is not None:
        ordered = sorted(zip(candidates, scores), key=lambda x: x[1], reverse=True)
        pipeline["rerank"] = _stage([(c.chunk_id, sc) for c, sc in ordered],
                                     (time.perf_counter() - t0) * 1000)
        final = []
        for c, sc in ordered[: s.TOP_K_FINAL]:
            final.append(RetrievedChunk(**{**c.__dict__, "score": round(float(sc), 6), "is_reranked": True}))
    else:
        pipeline["rerank"]["latency_ms"] = round((time.perf_counter() - t0) * 1000, 1)
        final = candidates[: s.TOP_K_FINAL]
    pipeline["final"] = _stage([(c.chunk_id, c.score) for c in final], 0.0)
    log.info("Retrieved %d vector / %d keyword hits -> %d final", len(vector_hits), len(keyword_hits), len(final))
    return RetrievalResult(final=final, candidates=candidates, pipeline=pipeline)
