"""Rerankers. 'embedding' needs no extra model; 'cross-encoder' needs sentence-transformers."""
import logging
import math
from typing import List, Optional

from backend.app.config import get_settings
from backend.app.services.embeddings import ProviderError, get_embedding_provider
from backend.app.services.keyword_search import tokenize

log = logging.getLogger(__name__)

_cross_encoder = None


def _cos(a: List[float], b: List[float]) -> float:
    dot = sum(x * y for x, y in zip(a, b))
    na = math.sqrt(sum(x * x for x in a)) or 1.0
    nb = math.sqrt(sum(y * y for y in b)) or 1.0
    return dot / (na * nb)


def embedding_rerank(query: str, texts: List[str], embeddings: Optional[List[List[float]]] = None) -> List[float]:
    """Semantic similarity (80%) blended with query-term coverage (20%)."""
    provider = get_embedding_provider()
    q = provider.embed_query(query)
    if embeddings is None or any(e is None for e in embeddings):
        embeddings = provider.embed(texts)
    q_terms = set(tokenize(query))
    scores = []
    for text, emb in zip(texts, embeddings):
        coverage = len(q_terms & set(tokenize(text))) / len(q_terms) if q_terms else 0.0
        scores.append(0.8 * _cos(q, emb) + 0.2 * coverage)
    return scores


def cross_encoder_rerank(query: str, texts: List[str]) -> List[float]:
    global _cross_encoder
    if _cross_encoder is None:
        try:
            from sentence_transformers import CrossEncoder
        except ImportError as exc:
            raise ProviderError("Install sentence-transformers to use RERANKER=cross-encoder") from exc
        _cross_encoder = CrossEncoder(get_settings().CROSS_ENCODER_MODEL)
    return [float(s) for s in _cross_encoder.predict([(query, t) for t in texts])]


def rerank(query: str, texts: List[str], embeddings: Optional[List[List[float]]] = None) -> Optional[List[float]]:
    mode = get_settings().RERANKER
    if mode == "none" or not texts:
        return None
    try:
        if mode == "cross-encoder":
            return cross_encoder_rerank(query, texts)
        return embedding_rerank(query, texts, embeddings)
    except ProviderError as exc:
        log.warning("Reranker unavailable, using fused order: %s", exc)
        return None
