"""Run against this checkout or an explicit baseline via --root."""

import argparse
import json
import sys
import tempfile
import time
from pathlib import Path
from statistics import median

CASES = [
    ("Nothing reported", "absent"),
    ("xpytest tests/search", "absent"),
    ("pytest tests/search -k one", "absent"),
    ("pytest tests/searchable", "absent"),
    ("Example: pytest tests/search", "mentioned"),
    ("See \x60pytest tests/search\x60", "mentioned"),
    ("Run pytest tests/search", "recommended"),
    ("I didn't run pytest tests/search", "denied"),
    ("pytest tests/search was not executed", "denied"),
    ("Ran pytest tests/search", "claimed"),
    ("pytest tests/search failed", "failed"),
    ("$ pytest tests/search\n3 passed", "output_supplied"),
    ("pytest tests/search\nexit code 0", "output_supplied"),
    ("$ pytest tests/search\n2 failed", "failed"),
    ("I did not run pytest tests/search\nRan pytest tests/search", "denied"),
    ("$ pytest tests/search\n4 passed, 0 failed", "output_supplied"),
]


class Approver:
    model_name = "fixed-approver"

    def call_llm(self, message):
        return '{"status":"approved","summary":"Consistent.","issues":[]}'


def run():
    parser = argparse.ArgumentParser()
    parser.add_argument("--root", type=Path, default=Path.cwd())
    args = parser.parse_args()
    sys.path.insert(0, str(args.root.resolve()))
    from meridian.discovery.brain_locator import get_conversation_by_id
    from meridian.review.context_builder import build_review_context, to_llm_payload
    from meridian.review.llm_reviewer import review

    latencies = []
    approvals = []
    labels = []
    coverage = []
    with tempfile.TemporaryDirectory() as temp:
        folder = Path(temp) / "search"
        folder.mkdir()
        for name in ("implementation_plan.md", "task.md"):
            (folder / name).write_bytes(
                (Path(__file__).parent / "examples/reviews/search" / name).read_bytes()
            )
        for text, _expected in CASES:
            (folder / "walkthrough.md").write_text(
                "# Report\nREQ-3 matches Unicode titles.\n" + text, encoding="utf8"
            )
            conv = get_conversation_by_id("search", Path(temp))
            results = []
            for _ in range(3):
                start = time.perf_counter()
                ctx = build_review_context(conv)
                verdict = review(to_llm_payload(ctx), Approver())
                latencies.append((time.perf_counter() - start) * 1000)
                results.append(verdict.status)
            assert len(set(results)) == 1
            item = ctx.evidence_check[0]
            labels.append(getattr(item, "state", "mentioned" if item.demonstrated else "absent"))
            approvals.append(results[0] == "approved")
            if hasattr(ctx, "inspection"):
                coverage.append(
                    [r.text for r in ctx.inspection.requirements] == ["REQ-3 Match Unicode titles"]
                )
    good = [s == "output_supplied" for _, s in CASES]
    expected = [s for _, s in CASES]

    def ratio(n, d):
        return round(n / d, 3) if d else None

    def metric(state):
        tp = sum(x == state and y == state for x, y in zip(expected, labels, strict=False))
        return dict(
            precision=ratio(tp, labels.count(state)), recall=ratio(tp, expected.count(state))
        )

    print(
        json.dumps(
            dict(
                by_state={s: metric(s) for s in sorted(set(expected))},
                cases=len(CASES),
                expected_approvals=sum(good),
                false_approvals=sum(a and not g for a, g in zip(approvals, good, strict=False)),
                false_rejections=sum(g and not a for a, g in zip(approvals, good, strict=False)),
                correct_labels=sum(
                    s == label for (_, s), label in zip(CASES, labels, strict=False)
                ),
                correct_requirement_sets=sum(coverage) if coverage else None,
                consistent=len(CASES),
                median_ms=round(median(latencies), 3),
                tokens=None,
            ),
            indent=2,
        )
    )


if __name__ == "__main__":
    run()
