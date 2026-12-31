"""
meridian/discovery/brain_locator.py
-------------------------------------
Locate and load Antigravity's per-conversation "brain" directory artifacts.

Only *discovery* and *loading* are performed here — no LLM calls, no review
logic of any kind.

Antigravity stores conversation artifacts at::

    <base_dir>/<conversation-id>/

where ``base_dir`` defaults to ``~/.gemini/antigravity/brain``.

Each conversation-id subfolder may contain:

* ``implementation_plan.md``  — structured plan written by the planning agent.
* ``task.md``                 — TODO checklist maintained during execution.

Public API
----------
- ``ConversationArtifacts``     — dataclass describing one conversation folder.
- ``list_conversations()``      — scan base_dir, return sorted list.
- ``get_latest_conversation()`` — convenience wrapper for the most-recent entry.
- ``load_plan_for_conversation()`` — parse ``implementation_plan.md`` via the
  existing ``meridian.parser.plan_parser`` module.
"""

from __future__ import annotations

import dataclasses
from pathlib import Path
from typing import TYPE_CHECKING

if TYPE_CHECKING:
    # Imported lazily at runtime inside load_plan_for_conversation to avoid
    # a hard circular dependency if this module is ever imported early.
    from meridian.parser.plan_parser import ImplementationPlan


# ---------------------------------------------------------------------------
# Default base directory
# ---------------------------------------------------------------------------


def _default_base_dir() -> Path:
    """
    Return the default Antigravity brain directory.

    Uses ``pathlib.Path.home()`` so the path is always resolved relative to
    the current user's home directory — no hardcoded ``C:\\Users\\...`` paths.
    """
    return Path.home() / ".gemini" / "antigravity" / "brain"


# ---------------------------------------------------------------------------
# Data model
# ---------------------------------------------------------------------------


@dataclasses.dataclass
class ConversationArtifacts:
    """
    All known artifact paths for a single Antigravity conversation.

    Attributes
    ----------
    conversation_id:
        The name of the subdirectory under ``brain_dir``'s parent — typically
        a UUID-like string assigned by Antigravity (e.g.
        ``"6c11383a-2960-40f2-8577-eb366bc774ef"``).
    brain_dir:
        Absolute ``Path`` to the conversation's directory.
    implementation_plan_path:
        ``Path`` to ``implementation_plan.md`` inside ``brain_dir``, or
        ``None`` if that file does not exist.
    task_path:
        ``Path`` to ``task.md`` inside ``brain_dir``, or ``None`` if that
        file does not exist.
    walkthrough_path:
        ``Path`` to ``walkthrough.md`` inside ``brain_dir``, or ``None`` if
        that file does not exist.
    """

    conversation_id: str
    brain_dir: Path
    implementation_plan_path: Path | None
    task_path: Path | None
    walkthrough_path: Path | None


# ---------------------------------------------------------------------------
# Discovery helpers
# ---------------------------------------------------------------------------

_PLAN_FILENAME = "implementation_plan.md"
_TASK_FILENAME = "task.md"
_WALKTHROUGH_FILENAME = "walkthrough.md"


def _mtime(path: Path) -> float:
    """Return the modification time of *path* (stat fallback: 0.0)."""
    try:
        return path.stat().st_mtime
    except OSError:
        return 0.0


def _build_artifacts(subdir: Path) -> ConversationArtifacts:
    """
    Construct a :class:`ConversationArtifacts` for a single conversation
    directory *subdir*.

    Files that do not exist are represented as ``None``; no exception is raised.
    """
    plan_candidate = subdir / _PLAN_FILENAME
    task_candidate = subdir / _TASK_FILENAME
    walkthrough_candidate = subdir / _WALKTHROUGH_FILENAME
    return ConversationArtifacts(
        conversation_id=subdir.name,
        brain_dir=subdir,
        implementation_plan_path=plan_candidate
        if plan_candidate.is_file() and not plan_candidate.is_symlink()
        else None,
        task_path=task_candidate
        if task_candidate.is_file() and not task_candidate.is_symlink()
        else None,
        walkthrough_path=walkthrough_candidate
        if walkthrough_candidate.is_file() and not walkthrough_candidate.is_symlink()
        else None,
    )


# ---------------------------------------------------------------------------
# Public API
# ---------------------------------------------------------------------------


def list_conversations(base_dir: Path | None = None) -> list[ConversationArtifacts]:
    """
    Scan *base_dir* for conversation subdirectories and return their artifacts.

    Parameters
    ----------
    base_dir:
        Root directory that contains per-conversation subdirectories.
        Defaults to ``~/.gemini/antigravity/brain``.

    Returns
    -------
    list[ConversationArtifacts]
        One entry per immediate subdirectory found inside *base_dir*, sorted
        by directory modification time **descending** (most recently modified
        first).  Returns an empty list — without raising — if *base_dir* does
        not exist or contains no subdirectories.
    """
    root = base_dir if base_dir is not None else _default_base_dir()

    if not root.is_dir():
        return []

    try:
        subdirs = [entry for entry in root.iterdir() if entry.is_dir() and not entry.is_symlink()]
    except OSError:
        return []
    subdirs.sort(key=lambda d: (_mtime(d), d.name), reverse=True)

    return [_build_artifacts(d) for d in subdirs]


def get_latest_conversation(base_dir: Path | None = None) -> ConversationArtifacts | None:
    """
    Return the most recently modified conversation, or ``None``.

    This is a convenience wrapper around :func:`list_conversations` that
    returns only the first (newest) entry, or ``None`` when no conversations
    are found.

    Parameters
    ----------
    base_dir:
        Passed directly to :func:`list_conversations`.  Defaults to the
        standard Antigravity brain directory.

    Returns
    -------
    ConversationArtifacts | None
        The most recently modified conversation, or ``None`` if *base_dir*
        does not exist or has no subdirectories.
    """
    root = base_dir if base_dir is not None else _default_base_dir()
    try:
        latest = max(
            (p for p in root.iterdir() if p.is_dir() and not p.is_symlink()),
            key=lambda p: (_mtime(p), p.name),
            default=None,
        )
    except OSError:
        return None
    return _build_artifacts(latest) if latest else None


def get_conversation_by_id(
    conversation_id: str,
    base_dir: Path | None = None,
) -> ConversationArtifacts | None:
    """
    Find a specific conversation by its ID, or ``None``.

    Only inspect a direct child with an exact name.

    Parameters
    ----------
    conversation_id:
        The conversation ID to find.
    base_dir:
        Passed directly to :func:`list_conversations`.  Defaults to the
        standard Antigravity brain directory.

    Returns
    -------
    ConversationArtifacts | None
        The conversation artifacts, or ``None`` if no matching conversation
        is found.
    """
    if (
        not conversation_id
        or conversation_id in (".", "..")
        or any(c in conversation_id for c in "/\\:\0")
    ):
        return None
    root = base_dir if base_dir is not None else _default_base_dir()
    try:
        for entry in root.iterdir():
            if entry.name == conversation_id and not entry.is_symlink() and entry.is_dir():
                return _build_artifacts(entry)
    except OSError:
        return None
    return None


def load_plan_for_conversation(
    artifacts: ConversationArtifacts,
) -> ImplementationPlan | None:
    """
    Parse the ``implementation_plan.md`` for *artifacts* and return the
    structured :class:`~meridian.parser.plan_parser.ImplementationPlan`.

    The import of :func:`~meridian.parser.plan_parser.parse_implementation_plan`
    is performed lazily inside this function so that ``brain_locator`` can be
    imported without pulling in ``markdown-it-py`` unnecessarily.

    Parameters
    ----------
    artifacts:
        A :class:`ConversationArtifacts` instance, typically obtained from
        :func:`list_conversations` or :func:`get_latest_conversation`.

    Returns
    -------
    ImplementationPlan | None
        The parsed plan, or ``None`` if ``artifacts.implementation_plan_path``
        is ``None`` (i.e. no ``implementation_plan.md`` was found).
    """
    if artifacts.implementation_plan_path is None:
        return None

    from meridian.parser.plan_parser import parse_implementation_plan  # lazy import

    return parse_implementation_plan(str(artifacts.implementation_plan_path))


# ---------------------------------------------------------------------------
# CLI entry point
# ---------------------------------------------------------------------------

if __name__ == "__main__":
    latest = get_latest_conversation()

    if latest is None:
        print("No conversations found in the default brain directory.")
        print(f"  Looked in: {_default_base_dir()}")
    else:
        print(f"Latest conversation: {latest.conversation_id}")
        print(f"  Directory : {latest.brain_dir}")
        print(
            f"  Plan      : "
            f"{'found → ' + str(latest.implementation_plan_path) if latest.implementation_plan_path else 'not found'}"
        )
        print(
            f"  Tasks     : "
            f"{'found → ' + str(latest.task_path) if latest.task_path else 'not found'}"
        )
