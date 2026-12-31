#!/usr/bin/env python3
"""
audit_batch_review.py
----------------------
One-off batch audit tool for Meridian.

Reviews EVERY conversation currently in the Antigravity brain directory using
the same Meridian review pipeline used by ``python -m meridian.cli review``.

WARNING
-------
This consumes real API quota — one LLM call per conversation.
Do NOT run without reading Phase 5 of AUDIT_REPORT.md first.

Usage
-----
    # Dry run — validates imports and prints the conversation list, no API calls
    python audit_batch_review.py --dry-run

    # Full run (requires GEMINI_API_KEY to be set)
    python audit_batch_review.py --confirm

    # Save results to a custom output file
    python audit_batch_review.py --confirm --output my_results.md

    # Limit to first N conversations (useful for spot-checks)
    python audit_batch_review.py --confirm --limit 10
"""

from __future__ import annotations

import argparse
import datetime
import sys
import traceback
from pathlib import Path


def _discover_conversations(base_dir: Path | None) -> list:
    """Return all conversations from the brain directory."""
    from meridian.discovery.brain_locator import list_conversations

    return list_conversations(base_dir)


def _run_single(conv) -> dict:
    """
    Run a single review and return a result dict with keys:
        conversation_id, timestamp, status, overall_severity, summary,
        issue_count, missing_artifacts, exception
    """
    result: dict = {
        "conversation_id": conv.conversation_id,
        "timestamp": "",
        "status": "",
        "overall_severity": "",
        "summary": "",
        "issue_count": 0,
        "missing_artifacts": [],
        "exception": "",
    }
    try:
        from meridian.review.context_builder import build_review_context, to_llm_payload
        from meridian.review.llm_reviewer import review as run_review

        ctx = build_review_context(conv)
        result["missing_artifacts"] = ctx.missing_artifacts

        if len(ctx.missing_artifacts) == 3:
            result["status"] = "skipped_no_artifacts"
            result["summary"] = "All three artifacts missing — nothing to review."
            return result

        payload = to_llm_payload(ctx)
        verdict = run_review(payload)

        result["status"] = verdict.status
        result["overall_severity"] = verdict.overall_severity
        result["summary"] = verdict.summary
        result["issue_count"] = len(verdict.issues)
        result["timestamp"] = datetime.datetime.now(datetime.timezone.utc).isoformat()

    except Exception:
        result["exception"] = traceback.format_exc()
        result["status"] = "error"

    return result


def _format_markdown_report(results: list[dict], dry_run: bool = False) -> str:
    """Format results as a markdown report."""
    lines = [
        "# Meridian Batch Audit Results",
        "",
        f"**Generated:** {datetime.datetime.now(datetime.timezone.utc).isoformat()}",
        f"**Conversations reviewed:** {len(results)}",
        "",
    ]

    if dry_run:
        lines += [
            "> **DRY RUN** — No API calls were made. Showing conversation list only.",
            "",
        ]

    error_count = sum(1 for r in results if r["exception"])
    skip_count = sum(1 for r in results if r["status"] == "skipped_no_artifacts")

    lines += [
        f"**Errors:** {error_count}  ",
        f"**Skipped (no artifacts):** {skip_count}  ",
        f"**Reviewed:** {len(results) - error_count - skip_count}",
        "",
        "---",
        "",
        "## Results",
        "",
    ]

    for r in results:
        lines.append(f"### `{r['conversation_id']}`")
        lines.append("")
        if r["exception"]:
            lines.append("**Status:** ERROR")
            lines.append("")
            lines.append("```")
            lines.append(r["exception"].strip())
            lines.append("```")
        elif dry_run:
            missing = r.get("missing_artifacts", [])
            found = [
                a
                for a in ["implementation_plan.md", "task.md", "walkthrough.md"]
                if a not in missing
            ]
            lines.append(f"**Artifacts present:** {', '.join(found) if found else 'none'}")
            lines.append(f"**Artifacts missing:** {', '.join(missing) if missing else 'none'}")
        else:
            lines.append(f"**Status:** {r['status']}")
            lines.append(f"**Overall severity:** {r['overall_severity']}")
            lines.append(f"**Issues:** {r['issue_count']}")
            if r["missing_artifacts"]:
                lines.append(f"**Missing artifacts:** {', '.join(r['missing_artifacts'])}")
            lines.append("")
            lines.append(f"**Summary:** {r['summary']}")
        lines.append("")

    return "\n".join(lines)


def main() -> int:
    parser = argparse.ArgumentParser(
        description="Meridian batch audit tool — reviews all conversations in the brain directory."
    )
    parser.add_argument(
        "--dry-run",
        action="store_true",
        help="Print the conversation list without making any API calls.",
    )
    parser.add_argument(
        "--confirm",
        action="store_true",
        help="Actually run the reviews (required to prevent accidental API usage).",
    )
    parser.add_argument(
        "--limit",
        type=int,
        default=None,
        metavar="N",
        help="Limit to the first N conversations.",
    )
    parser.add_argument(
        "--output",
        type=Path,
        default=Path("audit_batch_review_results.md"),
        help="Output file path (default: audit_batch_review_results.md).",
    )
    parser.add_argument(
        "--base-dir",
        type=Path,
        default=None,
        help="Override the Antigravity brain directory path.",
    )

    args = parser.parse_args()

    if not args.dry_run and not args.confirm:
        print(
            "Error: You must pass either --dry-run or --confirm.\n"
            "  --dry-run  Validate imports and print conversation list without API calls.\n"
            "  --confirm  Actually run reviews (consumes API quota).",
            file=sys.stderr,
        )
        return 1

    # Discover conversations.
    try:
        conversations = _discover_conversations(args.base_dir)
    except Exception as exc:
        print(f"Error discovering conversations: {exc}", file=sys.stderr)
        return 1

    if not conversations:
        print("No conversations found in the brain directory. Nothing to audit.", file=sys.stderr)
        return 0

    if args.limit is not None:
        conversations = conversations[: args.limit]

    print(f"Found {len(conversations)} conversation(s) to process.", file=sys.stderr)

    results: list[dict] = []

    if args.dry_run:
        # Collect artifact presence info — no API calls.
        for conv in conversations:
            try:
                from meridian.review.context_builder import build_review_context

                ctx = build_review_context(conv)
                missing = ctx.missing_artifacts
            except Exception:
                missing = ["(error reading artifacts)"]
            results.append(
                {
                    "conversation_id": conv.conversation_id,
                    "timestamp": "",
                    "status": "",
                    "overall_severity": "",
                    "summary": "",
                    "issue_count": 0,
                    "missing_artifacts": missing,
                    "exception": "",
                }
            )
        print(f"Dry run complete — {len(results)} conversation(s) discovered.", file=sys.stderr)
    else:
        # Full run.
        for i, conv in enumerate(conversations, start=1):
            print(
                f"[{i}/{len(conversations)}] Reviewing {conv.conversation_id}...",
                file=sys.stderr,
            )
            result = _run_single(conv)
            results.append(result)
            if result["exception"]:
                # Print first 200 chars of the traceback for quick visibility.
                print(f"  ERROR: {result['exception'][:200]}", file=sys.stderr)
            else:
                print(
                    f"  Status: {result['status']} | Severity: {result['overall_severity']}",
                    file=sys.stderr,
                )

    report = _format_markdown_report(results, dry_run=args.dry_run)
    args.output.write_text(report, encoding="utf-8")
    print(f"\nResults written to: {args.output}", file=sys.stderr)

    # Exit non-zero if any reviews errored.
    error_count = sum(1 for r in results if r["exception"])
    return 1 if error_count > 0 else 0


if __name__ == "__main__":
    sys.exit(main())
