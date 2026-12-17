"""LLM-as-judge evaluation of an answer (RAGAS-style metrics, scored 0..1)."""
import json
import logging
import re
from typing import List, Optional

from backend.app.services.llm import get_llm

log = logging.getLogger(__name__)

EVAL_SYSTEM = (
    "You are a strict evaluator for a retrieval-augmented QA system. Score each metric from 0 to 1:\n"
    "- faithfulness: every claim in the answer is supported by the context\n"
    "- answer_relevancy: the answer directly addresses the question\n"
    "- context_precision: the retrieved context is relevant to the question\n"
    "- context_recall: the context contains the information needed to answer\n"
    'Reply with JSON only: {"faithfulness": x, "answer_relevancy": x, "context_precision": x, '
    '"context_recall": x, "reasoning": "one or two sentences"}'
)

METRICS = ("faithfulness", "answer_relevancy", "context_precision", "context_recall")


def _clip(v) -> Optional[float]:
    try:
        return max(0.0, min(1.0, float(v)))
    except (TypeError, ValueError):
        return None


def parse_scores(raw: str) -> Optional[dict]:
    m = re.search(r"\{.*\}", raw, re.DOTALL)
    if not m:
        return None
    try:
        data = json.loads(m.group(0))
    except json.JSONDecodeError:
        return None
    out = {k: _clip(data.get(k)) for k in METRICS}
    out["reasoning"] = str(data.get("reasoning", ""))[:1000]
    return out


def evaluate_answer(question: str, answer: str, contexts: List[str]) -> Optional[dict]:
    ctx = "\n\n".join(f"[{i + 1}] {c[:1200]}" for i, c in enumerate(contexts)) or "(no context)"
    messages = [
        {"role": "system", "content": EVAL_SYSTEM},
        {"role": "user", "content": f"Question:\n{question}\n\nContext:\n{ctx}\n\nAnswer:\n{answer}"},
    ]
    try:
        raw = get_llm().chat(messages, temperature=0.0)
    except Exception as exc:
        log.warning("Evaluation skipped: %s", exc)
        return None
    scores = parse_scores(raw)
    if scores is None:
        log.warning("Evaluator returned unparseable output")
    return scores
