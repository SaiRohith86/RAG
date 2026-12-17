"""Reciprocal Rank Fusion: combine several ranked lists into one."""
from collections import defaultdict
from typing import Dict, List, Sequence, Tuple


def reciprocal_rank_fusion(ranked_lists: Sequence[Sequence[str]], k: int = 60) -> List[Tuple[str, float]]:
    """score(d) = sum over lists of 1 / (k + rank), rank starting at 1."""
    scores: Dict[str, float] = defaultdict(float)
    for ranked in ranked_lists:
        seen = set()
        for rank, doc_id in enumerate(ranked, start=1):
            if doc_id in seen:
                continue
            seen.add(doc_id)
            scores[doc_id] += 1.0 / (k + rank)
    return sorted(scores.items(), key=lambda x: (-x[1], x[0]))
