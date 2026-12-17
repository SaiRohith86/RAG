"""Golden-set evaluation: run eval/golden.json through the real pipeline.

Usage (from repo root, documents already indexed):
    python scripts/run_golden.py                 # uses .env providers
    LLM_PROVIDER=fake EMBEDDING_PROVIDER=fake python scripts/run_golden.py

Each question passes when an expected source is cited and at least one
expected keyword appears in the answer or cited snippets. Prints per-
question results plus aggregate faithfulness/relevancy (when evaluation
scores are available). Exit code 1 when the pass rate is below the
threshold in golden.json (override with --threshold).
"""
import argparse
import json
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))


def check_question(item: dict, result: dict) -> dict:
    """Pure pass/fail logic, unit-tested without a live pipeline."""
    cited = [c["document_name"] for c in result.get("citations", [])]
    haystack = (result.get("answer", "") + " " +
                " ".join(c.get("snippet", "") for c in result.get("citations", []))).lower()
    source_ok = not item.get("expected_sources") or any(s in cited for s in item["expected_sources"])
    keyword_ok = not item.get("expected_keywords") or any(
        k.lower() in haystack for k in item["expected_keywords"])
    return {"question": item["question"], "passed": bool(source_ok and keyword_ok),
            "source_ok": source_ok, "keyword_ok": keyword_ok, "cited": cited,
            "scores": result.get("scores")}


def summarize(results: list, threshold: float) -> dict:
    total = len(results)
    passed = sum(1 for r in results if r["passed"])
    def avg(key):
        vals = [r["scores"][key] for r in results
                if r.get("scores") and r["scores"].get(key) is not None]
        return round(sum(vals) / len(vals), 3) if vals else None
    return {"total": total, "passed": passed,
            "pass_rate": round(passed / total, 3) if total else 0.0,
            "threshold": threshold,
            "avg_faithfulness": avg("faithfulness"),
            "avg_answer_relevancy": avg("answer_relevancy")}


def main() -> int:
    ap = argparse.ArgumentParser(description="Run the golden-set evaluation")
    ap.add_argument("--file", default=str(ROOT / "eval" / "golden.json"))
    ap.add_argument("--threshold", type=float, default=None)
    args = ap.parse_args()

    spec = json.loads(Path(args.file).read_text(encoding="utf-8"))
    threshold = args.threshold if args.threshold is not None else spec.get("pass_threshold", 0.8)

    from sqlmodel import Session

    from backend.app.database import get_engine, init_db
    from backend.app.services import rag
    from backend.app.services.keyword_search import bm25_service

    init_db()
    results = []
    with Session(get_engine()) as session:
        bm25_service.reload_index(session)
        for item in spec["questions"]:
            result = rag.answer_question(session, item["question"], [])
            check = check_question(item, result)
            results.append(check)
            mark = "PASS" if check["passed"] else "FAIL"
            print(f"[{mark}] {item['question']}  cited={check['cited']}")
    summary = summarize(results, threshold)
    print(json.dumps(summary, indent=2))
    if summary["pass_rate"] < threshold:
        print(f"Golden set FAILED: {summary['pass_rate']:.0%} < {threshold:.0%}")
        return 1
    print("Golden set passed.")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
