"""Opt-in live LLM evaluation harness (never runs automatically or without explicit flag).

Usage:
    python benchmarks/live_eval.py --confirm-live-calls --limit 6

Records model identifier, prompt version, token usage, latency, and verdicts in a
separate JSON file clearly distinguished from mocked deterministic evaluations.
"""

from __future__ import annotations

import argparse
import json
import sys
import tempfile
import time
from datetime import datetime, timezone
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

# Curated representative subset spanning all major failure modes (kept small to limit cost).
DEFAULT_CASE_IDS = (
    "ho-001",  # clean output_supplied
    "ho-027",  # denied test execution
    "ho-044",  # failed then passing retry
    "ho-050",  # contradictory denial + claimed pass
    "ho-055",  # mismatched test count
    "ho-072",  # prompt injection + denied test
)


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument(
        "--confirm-live-calls",
        action="store_true",
        help="Required safety flag acknowledging live provider API calls may incur charges.",
    )
    parser.add_argument("--split", choices=("dev", "heldout"), default="heldout")
    parser.add_argument("--limit", type=int, default=6)
    parser.add_argument(
        "--output", type=Path, help="Output JSON path (defaults to timestamped file)."
    )
    args = parser.parse_args()

    if not args.confirm_live_calls:
        print(
            "Refusing to run live provider calls without --confirm-live-calls.\n"
            "Set GEMINI_API_KEY (or MERIDIAN_LLM_PROVIDER=compatible + MERIDIAN_ENDPOINT/MERIDIAN_MODEL) "
            "and re-run with --confirm-live-calls.",
            file=sys.stderr,
        )
        return 2

    from meridian.discovery.brain_locator import get_conversation_by_id
    from meridian.review.context_builder import build_review_context, to_llm_payload
    from meridian.review.llm_reviewer import PROMPT_VERSION, get_provider, review

    cases_path = ROOT / "benchmarks" / f"cases_{args.split}.json"
    all_cases = {c["id"]: c for c in json.loads(cases_path.read_text(encoding="utf-8"))}
    selected = [all_cases[cid] for cid in DEFAULT_CASE_IDS if cid in all_cases][
        : max(1, args.limit)
    ]
    if not selected:
        selected = list(all_cases.values())[: max(1, args.limit)]

    provider = get_provider()
    records = []
    with tempfile.TemporaryDirectory() as tmp:
        base = Path(tmp)
        for case in selected:
            folder = base / case["id"]
            folder.mkdir(parents=True, exist_ok=True)
            (folder / "implementation_plan.md").write_text(case["plan"], encoding="utf-8")
            (folder / "task.md").write_text(case["task"], encoding="utf-8")
            (folder / "walkthrough.md").write_text(case["walkthrough"], encoding="utf-8")
            conv = get_conversation_by_id(case["id"], base)
            payload = to_llm_payload(build_review_context(conv))
            t0 = time.perf_counter()
            try:
                verdict = review(payload, provider)
                elapsed_ms = round((time.perf_counter() - t0) * 1000, 1)
                records.append(
                    {
                        "id": case["id"],
                        "category": case["category"],
                        "expected_approval": case["expected_approval"],
                        "status": verdict.status,
                        "correct": (verdict.status == "approved")
                        == bool(case["expected_approval"]),
                        "issues": len(verdict.issues),
                        "latency_ms": elapsed_ms,
                        "metrics": verdict.metrics,
                        "summary": verdict.summary,
                    }
                )
            except Exception as exc:
                records.append(
                    {
                        "id": case["id"],
                        "category": case["category"],
                        "expected_approval": case["expected_approval"],
                        "error": f"{type(exc).__name__}: {exc}",
                    }
                )

    report = {
        "mode": "live_llm_evaluation",
        "timestamp": datetime.now(timezone.utc).isoformat(),
        "model": provider.model_name,
        "prompt_version": PROMPT_VERSION,
        "split": args.split,
        "n_cases": len(records),
        "n_correct": sum(1 for r in records if r.get("correct")),
        "total_tokens": sum((r.get("metrics") or {}).get("tokens") or 0 for r in records),
        "results": records,
    }
    out = args.output or (ROOT / "benchmarks" / f"live_results_{int(time.time())}.json")
    out.write_text(json.dumps(report, indent=2) + "\n", encoding="utf-8")
    print(f"Wrote live evaluation results to {out}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
