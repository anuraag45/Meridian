"""
meridian/review/context_builder.py
--------------------------------------
Assemble a single structured :class:`ReviewContext` from the three Antigravity
artifact parsers for one conversation.

No LLM calls are made here — this module only builds the payload that will
later be sent to an LLM.  It is pure data assembly: load, parse, collect.

Public API
----------
- :class:`ReviewContext`            — structured payload for one conversation.
- :func:`build_review_context`     — load and assemble from a
  :class:`~meridian.discovery.brain_locator.ConversationArtifacts`.
- :func:`to_llm_payload`           — convert a :class:`ReviewContext` to a
  plain JSON-serialisable :class:`dict`.

Dependencies
------------
All imports are lazy or guarded so that importing this module is cheap even
when optional artifact files are absent.
"""

from __future__ import annotations

import dataclasses
from typing import TYPE_CHECKING, Any

from meridian.review.inspection import Inspection, analyze, read_files

if TYPE_CHECKING:
    # Only imported during type-checking; real imports happen inside functions
    # so that circular-import risk and startup cost are both kept low.
    from meridian.parser.plan_parser import ImplementationPlan
    from meridian.parser.task_parser import TaskChecklist
    from meridian.parser.walkthrough_parser import Walkthrough
    from meridian.review.evidence_checker import EvidenceItem


# ---------------------------------------------------------------------------
# Data model
# ---------------------------------------------------------------------------


@dataclasses.dataclass
class ReviewContext:
    """
    All parsed artifacts for a single Antigravity conversation, ready to be
    assembled into an LLM prompt.

    Attributes
    ----------
    conversation_id:
        The UUID-like conversation identifier from Antigravity's brain
        directory name.
    plan:
        Parsed :class:`~meridian.parser.plan_parser.ImplementationPlan`, or
        ``None`` if ``implementation_plan.md`` was absent or could not be
        loaded.
    tasks:
        Parsed :class:`~meridian.parser.task_parser.TaskChecklist`, or
        ``None`` if ``task.md`` was absent or could not be loaded.
    walkthrough:
        Parsed :class:`~meridian.parser.walkthrough_parser.Walkthrough`, or
        ``None`` if ``walkthrough.md`` was absent or could not be loaded.
    missing_artifacts:
        Names of artifact files that were absent or failed to load, e.g.
        ``["task.md", "walkthrough.md"]``.  An empty list means all three
        artifacts were successfully loaded.
    """

    conversation_id: str
    plan: ImplementationPlan | None
    tasks: TaskChecklist | None
    walkthrough: Walkthrough | None
    missing_artifacts: list[str]
    evidence_check: list[EvidenceItem]
    inspection: Inspection | None = None


# ---------------------------------------------------------------------------
# Public API
# ---------------------------------------------------------------------------


def build_review_context(artifacts) -> ReviewContext:  # type: ignore[no-untyped-def]
    """
    Load and assemble a :class:`ReviewContext` from *artifacts*.

    Parameters
    ----------
    artifacts:
        A :class:`~meridian.discovery.brain_locator.ConversationArtifacts`
        instance describing the paths to the three artifact files.

    Returns
    -------
    ReviewContext
        Always returns a :class:`ReviewContext`.  Missing or unreadable files
        result in ``None`` fields and their names added to
        ``missing_artifacts``; no exception is raised.
    """
    from meridian.parser.plan_parser import _parse_source as parse_plan
    from meridian.parser.task_parser import _parse_source as parse_tasks
    from meridian.parser.walkthrough_parser import _parse_source as parse_walk
    from meridian.review.evidence_checker import extract_verification_commands

    result = Inspection(artifacts.conversation_id)
    docs = read_files(
        [
            artifacts.implementation_plan_path,
            artifacts.task_path,
            getattr(artifacts, "walkthrough_path", None),
        ],
        result,
    )
    parsed: list[Any] = []
    for (name, text), parser in zip(
        docs.items(), (parse_plan, parse_tasks, parse_walk), strict=False
    ):
        try:
            parsed.append(parser(text) if text else None)
        except (ValueError, IndexError, RecursionError, KeyError, TypeError) as exc:
            parsed.append(None)
            if name not in result.missing_or_unreadable:
                result.missing_or_unreadable.append(name)
            result.block("Parser failure", name, "Inspect Markdown structure.")
            result.diagnostics.append(f"{name} / {type(exc).__name__}")
    plan, tasks, walk = parsed
    analyze(result, docs, extract_verification_commands(plan))
    return ReviewContext(
        result.conversation_id,
        plan,
        tasks,
        walk,
        result.missing_or_unreadable,
        result.evidence,
        result,
    )


def to_llm_payload(context: ReviewContext) -> dict:
    """
    Convert a :class:`ReviewContext` into a plain JSON-serialisable
    :class:`dict`.

    The structure is::

        {
            "conversation_id": "...",
            "plan":        { ... } | null,
            "tasks":       { ... } | null,
            "walkthrough": { ... } | null,
            "missing_artifacts": [...]
        }

    Each non-``None`` artifact is converted via :func:`dataclasses.asdict`.
    ``None`` artifacts become JSON ``null`` (Python ``None``).

    Parameters
    ----------
    context:
        A fully assembled :class:`ReviewContext`.

    Returns
    -------
    dict
        JSON-serialisable mapping suitable for use as an LLM prompt payload or
        for persistence via :func:`json.dumps`.
    """
    return {
        "conversation_id": context.conversation_id,
        "inspection": dataclasses.asdict(context.inspection) if context.inspection else None,
        "plan": dataclasses.asdict(context.plan) if context.plan is not None else None,
        "tasks": dataclasses.asdict(context.tasks) if context.tasks is not None else None,
        "walkthrough": (
            dataclasses.asdict(context.walkthrough) if context.walkthrough is not None else None
        ),
        "missing_artifacts": context.missing_artifacts,
        "evidence_check": [dataclasses.asdict(item) for item in context.evidence_check],
    }
