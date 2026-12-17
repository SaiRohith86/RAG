"""BM25 keyword index over all chunks. Rebuilt from the database on startup and after changes."""
import logging
import re
import threading
from typing import List, Tuple

from rank_bm25 import BM25Okapi
from sqlmodel import Session, select

from backend.app.models import Chunk, Document

log = logging.getLogger(__name__)

STOPWORDS = set(
    "a an and are as at be by for from has have how in is it its of on or that the this to was were what "
    "when where which who why will with does did do can i you we they".split()
)


def tokenize(text: str) -> List[str]:
    return [t for t in re.findall(r"[a-z0-9]+", text.lower()) if t not in STOPWORDS]


class BM25Service:
    def __init__(self) -> None:
        self._lock = threading.RLock()
        self._ids: List[str] = []
        self._bm25: BM25Okapi | None = None

    def reload_index(self, session: Session) -> int:
        rows = session.exec(
            select(Chunk.id, Chunk.text).join(Document).where(Document.status == "indexed")
        ).all()
        with self._lock:
            self._ids = [r[0] for r in rows]
            corpus = [tokenize(r[1]) for r in rows]
            self._bm25 = BM25Okapi(corpus) if corpus else None
        log.info("BM25 index loaded with %d chunks", len(rows))
        return len(rows)

    def search(self, query: str, k: int) -> List[Tuple[str, float]]:
        with self._lock:
            if not self._bm25:
                return []
            scores = self._bm25.get_scores(tokenize(query))
            ranked = sorted(zip(self._ids, scores), key=lambda x: x[1], reverse=True)
        return [(cid, float(sc)) for cid, sc in ranked[:k] if sc > 0]

    @property
    def size(self) -> int:
        return len(self._ids)


bm25_service = BM25Service()
