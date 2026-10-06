"""
meridian/cli.py
----------------
Command-line interface (CLI) entry point for the Meridian review system.

Wires together discovery, context building, and the LLM reviewer into a
single executable CLI tool.

Usage:
    python -m meridian.cli [menu] [--base-dir PATH]
    python -m meridian.cli review [--conversation-id ID] [--base-dir PATH]

Commands:
    menu    (default when no command is given) — list conversations
            interactively and pick one to review.
    review  — review a specific conversation (or the latest one).
"""

from __future__ import annotations

import argparse
import sys
from pathlib import Path

from meridian.discovery.brain_locator import (
    ConversationArtifacts,
    get_conversation_by_id,
    get_latest_conversation,
    list_conversations,
)
from meridian.review.context_builder import build_review_context, to_llm_payload
from meridian.review.llm_reviewer import review as run_review
from meridian.persistence.store import ReviewRecord, get_history, save_review


# ---------------------------------------------------------------------------
# Artifact presence indicator
# ---------------------------------------------------------------------------

def _artifact_indicator(conv: ConversationArtifacts) -> str:
    """
    Return a compact one-line string showing which artifacts are present.

    Example: ``plan:✅ task:✅ walkthrough:❌``
    """
    plan = "✅" if conv.implementation_plan_path is not None else "❌"
    task = "✅" if conv.task_path is not None else "❌"
    walkthrough = "✅" if conv.walkthrough_path is not None else "❌"
    return f"plan:{plan} task:{task} walkthrough:{walkthrough}"


def _is_interactive() -> bool:
    """Return True if stdin and stdout are both connected to interactive terminals."""
    return sys.stdin.isatty() and sys.stdout.isatty()


# ---------------------------------------------------------------------------
# Core review logic (shared by both "review" and "menu" commands)
# ---------------------------------------------------------------------------

def _run_review_for_conversation(conv: ConversationArtifacts) -> int:
    """
    Build a ReviewContext from *conv*, call the LLM reviewer, print the
    human-readable report, and return the appropriate exit code.

    Parameters
    ----------
    conv:
        A located :class:`~meridian.discovery.brain_locator.ConversationArtifacts`.

    Returns
    -------
    int
        - 0: Approved
        - 1: Changes requested, rejected, or all artifacts missing
        - 2: Tool execution failure (missing API key, network/model failure)
    """
    # 1. Build ReviewContext.
    ctx = build_review_context(conv)

    # 2. If all three artifacts are missing, exit 1 without calling LLM.
    if len(ctx.missing_artifacts) == 3:
        print(
            "Error: Nothing to review. All three artifacts "
            "(implementation_plan.md, task.md, walkthrough.md) are missing.",
            file=sys.stderr,
        )
        return 1

    # 3. Call LLM reviewer.
    try:
        payload = to_llm_payload(ctx)
        verdict = run_review(payload)
    except RuntimeError as exc:
        # RuntimeError means tool failed (missing key, SDK error, max retries).
        print(f"Error: {exc}", file=sys.stderr)
        return 2

    # 4. Persist the verdict (never raises — swallows errors with a warning).
    save_review(ctx.conversation_id, verdict, ctx.missing_artifacts)

    # 5. Print human-readable report.
    severity_emoji_map = {
        "critical": "🔴 CRITICAL",
        "moderate": "🟡 MODERATE",
        "minor": "🟢 MINOR",
        "none": "⚪ NONE",
    }
    issue_severity_emoji_map = {
        "critical": "🔴 CRITICAL",
        "moderate": "🟡 MODERATE",
        "minor": "🟢 MINOR",
    }
    status_map = {
        "approved": "✅ APPROVED",
        "changes_requested": "⚠️  CHANGES REQUESTED",
        "rejected": "❌ REJECTED",
    }
    status_text = status_map.get(verdict.status, verdict.status.upper())
    overall_sev_text = severity_emoji_map.get(verdict.overall_severity, verdict.overall_severity.upper())

    print(f"Conversation ID: {ctx.conversation_id}")
    print()
    print("Artifacts:")
    for name in ("implementation_plan.md", "task.md", "walkthrough.md"):
        status = "MISSING" if name in ctx.missing_artifacts else "FOUND"
        print(f"  - {name}: {status}")
    print()
    print(f"Verdict: {status_text} (Overall Severity: {overall_sev_text})")
    print()
    print("Summary:")
    print(verdict.summary)
    print()
    print("Issues:")
    if verdict.issues:
        for issue in verdict.issues:
            sev_label = issue_severity_emoji_map.get(issue.severity, issue.severity.upper())
            print(f"  - [{sev_label}] {issue.text}")
    else:
        print("  No issues identified.")

    # 5. Exit code: 0 for approved, 1 for changes_requested/rejected.
    return 0 if verdict.status == "approved" else 1


# ---------------------------------------------------------------------------
# "menu" command implementation
# ---------------------------------------------------------------------------

_MAX_MENU_ATTEMPTS = 5


def _interactive_session(base_dir: Path | None) -> int:
    """
    List all conversations interactively in a loop, let the user pick one to review,
    and continue looping until the user quits or an unrecoverable error occurs.
    """
    while True:
        conversations = list_conversations(base_dir)

        if not conversations:
            print("No conversations found.", file=sys.stderr)
            return 1

        # Print numbered list, most-recent-first (list_conversations already
        # returns them in that order).
        print("Available conversations:\n")
        for i, conv in enumerate(conversations, start=1):
            indicators = _artifact_indicator(conv)
            print(f"  [{i}] {conv.conversation_id} — {indicators}")
        print()

        # Prompt loop — up to _MAX_MENU_ATTEMPTS attempts.
        selected_conv = None
        for attempt in range(_MAX_MENU_ATTEMPTS):
            try:
                raw = input("Select a conversation number (or 'q' to quit): ").strip()
            except (EOFError, KeyboardInterrupt):
                print("\nCancelled.")
                return 0

            if raw.lower() == "q":
                print("Cancelled.")
                return 0

            try:
                index = int(raw)
            except ValueError:
                remaining = _MAX_MENU_ATTEMPTS - attempt - 1
                if remaining > 0:
                    print(f"  Invalid input '{raw}'. Please enter a number between 1 and {len(conversations)}.")
                continue

            if index < 1 or index > len(conversations):
                remaining = _MAX_MENU_ATTEMPTS - attempt - 1
                if remaining > 0:
                    print(f"  '{index}' is out of range. Please enter a number between 1 and {len(conversations)}.")
                continue

            # Valid selection
            selected_conv = conversations[index - 1]
            break

        if selected_conv is None:
            # Exhausted all attempts
            print(
                f"Too many invalid attempts ({_MAX_MENU_ATTEMPTS}). Giving up.",
                file=sys.stderr,
            )
            return 1

        print(f"\nReviewing: {selected_conv.conversation_id}\n")
        res = _run_review_for_conversation(selected_conv)
        if res == 2:
            return 2

        print()



# ---------------------------------------------------------------------------
# "history" command implementation
# ---------------------------------------------------------------------------

_HISTORY_STATUS_MAP = {
    "approved": "✅ APPROVED",
    "changes_requested": "⚠️  CHANGES REQUESTED",
    "rejected": "❌ REJECTED",
}


def _run_history(
    conversation_id: str | None = None,
    limit: int | None = None,
) -> int:
    """
    Display past review verdicts from the local SQLite history database.

    Parameters
    ----------
    conversation_id:
        When given, restrict output to this conversation.
    limit:
        Maximum number of records to show.

    Returns
    -------
    int
        Always 0 — viewing history is never a failure condition.
    """
    records = get_history(conversation_id=conversation_id, limit=limit)

    if not records:
        print("No review history found.")
        return 0

    severity_emoji_map = {
        "critical": "🔴 CRITICAL",
        "moderate": "🟡 MODERATE",
        "minor": "🟢 MINOR",
        "none": "⚪ NONE",
    }

    for record in records:
        status_text = _HISTORY_STATUS_MAP.get(record.status, record.status.upper())
        overall_sev_text = severity_emoji_map.get(record.overall_severity, record.overall_severity.upper())
        issue_count = len(record.issues)
        issues_str = "No issues" if issue_count == 0 else f"{issue_count} issue{'s' if issue_count != 1 else ''}"
        print(f"{record.timestamp}  {record.conversation_id}")
        print(f"  {status_text} (Overall Severity: {overall_sev_text}) — {issues_str}")
        print(f"  {record.summary}")
        print()

    return 0


# ---------------------------------------------------------------------------
# Main CLI entry point
# ---------------------------------------------------------------------------

def main(args_list: list[str] | None = None) -> int:
    """
    Main CLI entry point.

    Parameters
    ----------
    args_list:
        Optional list of arguments to parse.  If ``None``, parses
        ``sys.argv[1:]``.  An empty list (or empty ``sys.argv[1:]``) defaults
        to the ``menu`` command, providing an interactive-by-default experience.

    Returns
    -------
    int
        Exit code:
        - 0: Approved / quit from menu
        - 1: Changes requested, rejected, missing artifacts, or conversation
             not found
        - 2: Tool execution failure (e.g. missing API key, network / model
             failure)
    """
    if hasattr(sys.stdout, "reconfigure"):
        sys.stdout.reconfigure(encoding="utf-8", errors="replace")
    if hasattr(sys.stderr, "reconfigure"):
        sys.stderr.reconfigure(encoding="utf-8", errors="replace")

    # Resolve the effective argument list.
    effective = args_list if args_list is not None else sys.argv[1:]

    # Default to interactive menu when no arguments are supplied.
    if not effective:
        effective = ["menu"]

    parser = argparse.ArgumentParser(
        description="Meridian: AI Code-Review and Governance System"
    )
    subparsers = parser.add_subparsers(dest="command", required=True)

    # "review" subcommand — review a specific or latest conversation.
    review_parser = subparsers.add_parser("review", help="Review conversation artifacts")
    review_parser.add_argument(
        "--conversation-id",
        help="Specific conversation ID to review. If omitted, uses the latest conversation.",
    )
    review_parser.add_argument(
        "--base-dir",
        type=Path,
        help="Override path to the Antigravity brain directory.",
    )
    review_parser.add_argument(
        "--no-loop",
        action="store_true",
        default=False,
        help="Do not enter the interactive conversation picker loop after review completes.",
    )

    # "menu" subcommand — interactive conversation picker.
    menu_parser = subparsers.add_parser(
        "menu",
        help="Interactively browse and pick a conversation to review.",
    )
    menu_parser.add_argument(
        "--base-dir",
        type=Path,
        help="Override path to the Antigravity brain directory.",
    )

    # "history" subcommand — display past review verdicts.
    history_parser = subparsers.add_parser(
        "history",
        help="Show past review verdicts from local history.",
    )
    history_parser.add_argument(
        "--conversation-id",
        help="Filter history to a specific conversation ID.",
    )
    history_parser.add_argument(
        "--limit",
        type=int,
        metavar="N",
        help="Maximum number of records to show.",
    )

    parsed_args = parser.parse_args(effective)

    # ------------------------------------------------------------------
    # Dispatch
    # ------------------------------------------------------------------

    if parsed_args.command == "menu":
        if not _is_interactive():
            print("Error: menu requires an interactive terminal.", file=sys.stderr)
            return 1
        return _interactive_session(parsed_args.base_dir)

    if parsed_args.command == "history":
        _run_history(
            conversation_id=parsed_args.conversation_id,
            limit=parsed_args.limit,
        )
        if _is_interactive():
            return _interactive_session(getattr(parsed_args, "base_dir", None))
        return 0

    if parsed_args.command == "review":
        conv_id = parsed_args.conversation_id
        base_dir = parsed_args.base_dir

        # Locate the conversation.
        if conv_id:
            conv = get_conversation_by_id(conv_id, base_dir=base_dir)
        else:
            conv = get_latest_conversation(base_dir=base_dir)

        # Handle conversation not found.
        if conv is None:
            if conv_id:
                print(
                    f"Error: Conversation with ID '{conv_id}' not found.",
                    file=sys.stderr,
                )
            else:
                print(
                    "Error: No conversations found in the brain directory.",
                    file=sys.stderr,
                )
            return 1

        res = _run_review_for_conversation(conv)
        if res == 2:
            return 2
        if not parsed_args.no_loop and _is_interactive():
            return _interactive_session(base_dir)
        return res

    return 0


if __name__ == "__main__":
    sys.exit(main())
