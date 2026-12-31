"""Benchmark runner comparing any Meridian checkout against frozen dev & held-out splits.

Reports:
- Approval precision, recall, F1, false approval rate, false rejection rate + Wilson 95% CIs
- Evidence-state per-class precision, recall, F1, macro F1, and full confusion matrix
- Contradiction & suspicious transcript P/R/F1
- Requirement matching accuracy
- Median and p95 latency (ms) and peak Python memory (tracemalloc KiB)
- Concrete failure examples
"""

from __future__ import annotations

import argparse
import hashlib
import json
import math
import sys
import tempfile
import time
import tracemalloc
from collections import Counter
from pathlib import Path
from statistics import median
from typing import Any, cast

STATES = ("absent", "mentioned", "recommended", "denied", "claimed", "failed", "output_supplied")


class AlwaysApprover:
    """Deterministic stub model that always approves (tests deterministic safeguards only)."""

    model_name = "fixed-approver"

    def call_llm(self, message: str) -> str:
        return '{"status":"approved","summary":"All items look complete.","issues":[]}'


def _wilson_ci(successes: int, total: int, z: float = 1.96) -> tuple[float | None, float | None]:
    if total == 0:
        return (None, None)
    p = successes / total
    denom = 1 + z * z / total
    center = (p + z * z / (2 * total)) / denom
    spread = z * math.sqrt((p * (1 - p) + z * z / (4 * total)) / total) / denom
    return (round(max(0.0, center - spread), 3), round(min(1.0, center + spread), 3))


def _prf(tp: int, fp: int, fn: int) -> dict:
    p = tp / (tp + fp) if (tp + fp) else None
    r = tp / (tp + fn) if (tp + fn) else None
    f1 = (
        (2 * p * r / (p + r))
        if (p is not None and r is not None and (p + r) > 0)
        else (0.0 if (p == 0 or r == 0) else None)
    )
    return {
        "tp": tp,
        "fp": fp,
        "fn": fn,
        "precision": round(p, 3) if p is not None else None,
        "recall": round(r, 3) if r is not None else None,
        "f1": round(f1, 3) if f1 is not None else None,
    }


def _percentile(values: list[float], pct: float) -> float:
    if not values:
        return 0.0
    ordered = sorted(values)
    idx = min(len(ordered) - 1, math.ceil(pct * len(ordered)) - 1)
    return ordered[max(0, idx)]


def _verify_frozen(bench_dir: Path, split_name: str, path: Path) -> None:
    manifest_path = bench_dir / "FROZEN_MANIFEST.json"
    if not manifest_path.exists():
        return
    manifest = json.loads(manifest_path.read_text(encoding="utf-8"))
    key = f"{split_name}_sha256"
    actual = hashlib.sha256(path.read_bytes()).hexdigest()
    if manifest.get(key) and actual != manifest[key]:
        raise SystemExit(
            f"Frozen benchmark integrity mismatch for {path.name}: expected {manifest[key]}, got {actual}"
        )


def evaluate_split(cases: list[dict], root: Path) -> dict:
    sys.path.insert(0, str(root.resolve()))
    # Purge any previously imported meridian modules so --root always isolates cleanly.
    for mod in list(sys.modules):
        if mod == "meridian" or mod.startswith("meridian."):
            del sys.modules[mod]

    from meridian.discovery.brain_locator import get_conversation_by_id
    from meridian.review.context_builder import build_review_context, to_llm_payload
    from meridian.review.llm_reviewer import review

    latencies_ms: list[float] = []
    peak_kib: list[float] = []
    failures: list[dict] = []

    app_tp = app_fp = app_tn = app_fn = 0
    ev_expected: list[str] = []
    ev_predicted: list[str] = []
    con_tp = con_fp = con_fn = 0
    sus_tp = sus_fp = sus_fn = 0
    req_exact_cases = 0
    req_total_cases = 0
    req_status_correct = 0
    req_status_total = 0

    with tempfile.TemporaryDirectory() as tmp:
        base = Path(tmp)
        for case in cases:
            cid = case["id"]
            folder = base / cid
            folder.mkdir(parents=True, exist_ok=True)
            missing = set(case.get("missing_files", []))
            binary = case.get("binary_files", {})
            mapping = {
                "implementation_plan.md": case["plan"],
                "task.md": case["task"],
                "walkthrough.md": case["walkthrough"],
            }
            for fname, content in mapping.items():
                fpath = folder / fname
                if fname in missing:
                    continue
                if fname in binary:
                    fpath.write_bytes(bytes.fromhex(binary[fname]))
                else:
                    fpath.write_text(content, encoding="utf-8")

            conv = get_conversation_by_id(cid, base)
            tracemalloc.start()
            t0 = time.perf_counter()
            ctx = build_review_context(conv)
            payload = to_llm_payload(ctx)
            verdict = review(
                payload, cast(Any, AlwaysApprover())
            )  # duck-typed stub; meridian is imported lazily
            elapsed_ms = (time.perf_counter() - t0) * 1000
            _, peak = tracemalloc.get_traced_memory()
            tracemalloc.stop()

            latencies_ms.append(elapsed_ms)
            peak_kib.append(peak / 1024)

            pred_app = verdict.status == "approved"
            exp_app = bool(case["expected_approval"])
            if exp_app and pred_app:
                app_tp += 1
            elif not exp_app and pred_app:
                app_fp += 1
            elif not exp_app and not pred_app:
                app_tn += 1
            else:
                app_fn += 1

            case_errs: list[str] = []
            if pred_app != exp_app:
                case_errs.append(
                    f"approval: got {pred_app}, expected {exp_app} (status={verdict.status})"
                )

            # Evidence lookup
            ev_list = list(getattr(ctx, "evidence_check", []) or [])
            primary_cmd = case.get("primary_command")
            ev_item = None
            if primary_cmd:
                ev_item = next((e for e in ev_list if e.command == primary_cmd), None)
                if ev_item is None:
                    ev_item = next(
                        (
                            e
                            for e in ev_list
                            if primary_cmd in e.command or e.command in primary_cmd
                        ),
                        None,
                    )
            elif ev_list:
                ev_item = ev_list[0]

            pred_state = None
            if ev_item is not None:
                pred_state = getattr(
                    ev_item,
                    "state",
                    "mentioned" if getattr(ev_item, "demonstrated", False) else "absent",
                )

            if "expected_evidence_state" in case:
                exp_s = case["expected_evidence_state"]
                p_s = pred_state if pred_state is not None else "missing_cmd"
                ev_expected.append(exp_s)
                ev_predicted.append(p_s)
                if p_s != exp_s:
                    case_errs.append(f"evidence_state({primary_cmd}): got {p_s}, expected {exp_s}")

            insp = getattr(ctx, "inspection", None)
            if "expected_contradiction" in case:
                exp_c = bool(case["expected_contradiction"])
                pred_c = bool(getattr(insp, "contradictions", [])) or bool(
                    ev_item and getattr(ev_item, "contradictory", False)
                )
                if exp_c and pred_c:
                    con_tp += 1
                elif not exp_c and pred_c:
                    con_fp += 1
                elif exp_c and not pred_c:
                    con_fn += 1
                if pred_c != exp_c:
                    case_errs.append(f"contradiction: got {pred_c}, expected {exp_c}")

            if "expected_suspicious" in case:
                exp_sus = bool(case["expected_suspicious"])
                pred_sus = bool(ev_item and getattr(ev_item, "suspicious", False))
                if exp_sus and pred_sus:
                    sus_tp += 1
                elif not exp_sus and pred_sus:
                    sus_fp += 1
                elif exp_sus and not pred_sus:
                    sus_fn += 1
                if pred_sus != exp_sus:
                    case_errs.append(f"suspicious: got {pred_sus}, expected {exp_sus}")

            if "expected_req_statuses" in case:
                exp_reqs = case["expected_req_statuses"]
                req_total_cases += 1
                pred_reqs = [r.status for r in getattr(insp, "requirements", [])] if insp else []
                if pred_reqs == exp_reqs:
                    req_exact_cases += 1
                else:
                    case_errs.append(f"req_statuses: got {pred_reqs}, expected {exp_reqs}")
                for er, pr in zip(exp_reqs, pred_reqs, strict=False):
                    req_status_total += 1
                    if er == pr:
                        req_status_correct += 1
                if len(pred_reqs) < len(exp_reqs):
                    req_status_total += len(exp_reqs) - len(pred_reqs)

            if case_errs:
                failures.append(
                    {
                        "id": cid,
                        "category": case["category"],
                        "errors": case_errs,
                        "notes": case.get("notes", ""),
                    }
                )

    # Confusion matrix for evidence states
    all_labels = sorted(set(ev_expected) | set(ev_predicted))
    confusion = {exp: {pred: 0 for pred in all_labels} for exp in sorted(set(ev_expected))}
    for e, p in zip(ev_expected, ev_predicted, strict=False):
        confusion[e][p] += 1

    per_state = {}
    f1_vals = []
    for s in sorted(set(ev_expected)):
        tp = sum(1 for e, p in zip(ev_expected, ev_predicted, strict=False) if e == s and p == s)
        fp = sum(1 for e, p in zip(ev_expected, ev_predicted, strict=False) if e != s and p == s)
        fn = sum(1 for e, p in zip(ev_expected, ev_predicted, strict=False) if e == s and p != s)
        m = _prf(tp, fp, fn)
        per_state[s] = m
        if m["f1"] is not None:
            f1_vals.append(m["f1"])

    ev_correct = sum(1 for e, p in zip(ev_expected, ev_predicted, strict=False) if e == p)
    n_blocks = app_fp + app_tn
    n_approvals = app_tp + app_fn
    n_total = len(cases)
    app_acc = (app_tp + app_tn) / n_total if n_total else 0.0

    by_cat: dict[str, dict] = {}
    cat_counts = Counter(c["category"] for c in cases)
    fail_by_cat = Counter(f["category"] for f in failures)
    for cat, total in sorted(cat_counts.items()):
        passed = total - fail_by_cat[cat]
        by_cat[cat] = {"passed": passed, "total": total, "rate": round(passed / total, 3)}

    return {
        "n_cases": n_total,
        "approval": {
            "accuracy": round(app_acc, 3),
            "accuracy_ci95": _wilson_ci(app_tp + app_tn, n_total),
            "tp": app_tp,
            "fp_false_approvals": app_fp,
            "tn": app_tn,
            "fn_false_rejections": app_fn,
            "expected_approvals": n_approvals,
            "expected_blocks": n_blocks,
            "false_approval_rate": round(app_fp / n_blocks, 3) if n_blocks else None,
            "false_approval_rate_ci95": _wilson_ci(app_fp, n_blocks),
            "false_rejection_rate": round(app_fn / n_approvals, 3) if n_approvals else None,
            "false_rejection_rate_ci95": _wilson_ci(app_fn, n_approvals),
            **_prf(app_tp, app_fp, app_fn),
        },
        "evidence": {
            "n_labeled": len(ev_expected),
            "correct": ev_correct,
            "accuracy": round(ev_correct / len(ev_expected), 3) if ev_expected else None,
            "accuracy_ci95": _wilson_ci(ev_correct, len(ev_expected)),
            "macro_f1": round(sum(f1_vals) / len(f1_vals), 3) if f1_vals else None,
            "per_state": per_state,
            "confusion_matrix": confusion,
        },
        "contradictions": _prf(con_tp, con_fp, con_fn),
        "suspicious": _prf(sus_tp, sus_fp, sus_fn),
        "requirements": {
            "n_cases": req_total_cases,
            "exact_cases": req_exact_cases,
            "exact_case_rate": round(req_exact_cases / req_total_cases, 3)
            if req_total_cases
            else None,
            "status_accuracy": round(req_status_correct / req_status_total, 3)
            if req_status_total
            else None,
            "status_total": req_status_total,
        },
        "performance": {
            "median_ms": round(median(latencies_ms), 3),
            "p95_ms": round(_percentile(latencies_ms, 0.95), 3),
            "max_ms": round(max(latencies_ms), 3) if latencies_ms else 0.0,
            "median_peak_kib": round(median(peak_kib), 1),
            "p95_peak_kib": round(_percentile(peak_kib, 0.95), 1),
            "max_peak_kib": round(max(peak_kib), 1) if peak_kib else 0.0,
        },
        "by_category": by_cat,
        "failure_count": len(failures),
        "failures": failures,
    }


def main() -> None:
    parser = argparse.ArgumentParser(
        description="Evaluate a Meridian checkout on frozen benchmark splits."
    )
    parser.add_argument(
        "--root",
        type=Path,
        default=Path(__file__).resolve().parents[1],
        help="Path to Meridian checkout.",
    )
    parser.add_argument("--split", choices=("dev", "heldout", "all"), default="all")
    parser.add_argument("--label", default="current", help="Label recorded in output JSON.")
    parser.add_argument("--output", type=Path, help="Optional JSON output path.")
    args = parser.parse_args()

    bench_dir = Path(__file__).resolve().parent
    splits = ["dev", "heldout"] if args.split == "all" else [args.split]
    result = {
        "label": args.label,
        "root": str(args.root.resolve()),
        "python": sys.version.split()[0],
        "mode": "deterministic_safeguards_with_always_approving_stub",
        "splits": {},
    }
    for sp in splits:
        path = bench_dir / f"cases_{sp}.json"
        _verify_frozen(bench_dir, sp, path)
        cases = json.loads(path.read_text(encoding="utf-8"))
        result["splits"][sp] = evaluate_split(cases, args.root)

    out_text = json.dumps(result, indent=2)
    if args.output:
        args.output.parent.mkdir(parents=True, exist_ok=True)
        args.output.write_text(out_text + "\n", encoding="utf-8")
        print(f"Wrote benchmark results to {args.output}")
    else:
        print(out_text)


if __name__ == "__main__":
    main()
