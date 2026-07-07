"""
meridian/review/evidence_checker.py
--------------------------------------
Deterministically check whether verification commands listed in an
:class:`~meridian.parser.plan_parser.ImplementationPlan` actually appear
(were demonstrated) in the corresponding
:class:`~meridian.parser.walkthrough_parser.Walkthrough`.

No LLM calls are made here — this is pure string logic.  The result is a
list of :class:`EvidenceItem` objects that gets injected into the LLM prompt
so the model reasons with certainty instead of guessing.

Public API
----------
- :class:`EvidenceItem`                — one command + its demonstrated flag.
- :func:`extract_verification_commands` — pull commands from a plan's
  ``verification_plan`` dict.
- :func:`collect_walkthrough_text`     — flatten a walkthrough to a single
  searchable string.
- :func:`check_verification_evidence`  — orchestrate both and return a list
  of :class:`EvidenceItem`.

Command extraction rules
------------------------
Each string value in ``plan.verification_plan``'s lists may be:

1. **A fenced code block** (`` ```...``` ``) — every non-empty, non-comment
   line inside the fence is extracted as a separate command candidate.
   Comment lines are those whose first non-whitespace character is ``#``.

2. **Inline code** (`` `...` ``) — the backtick-delimited content is
   extracted as a candidate, *only* when the content contains at least one
   space character.  This heuristic filters out bare path/filename
   references like ``tests/fixtures/`` while keeping real shell commands
   like ``black --check app/`` or ``pytest tests/ -v``.

3. **Plain prose** — skipped entirely.  Bullets like
   ``"No regressions introduced."`` are not commands.

Duplicates are removed, preserving the order of first appearance.  Each
extracted candidate is stripped of surrounding whitespace.

Evidence detection
------------------
A command is considered *demonstrated* when its exact stripped string
appears as a **substring** anywhere in the collected walkthrough text
(case-sensitive).  This is intentionally strict: the LLM injected this
command verbatim from the plan, so an exact match is both achievable and
the only reliable signal.
"""

from __future__ import annotations

import dataclasses
import re
from typing import TYPE_CHECKING

if TYPE_CHECKING:
    from meridian.parser.plan_parser import ImplementationPlan
    from meridian.parser.walkthrough_parser import Walkthrough


# ---------------------------------------------------------------------------
# Data model
# ---------------------------------------------------------------------------

@dataclasses.dataclass
class EvidenceItem:
    """
    One verification command paired with its evidence status.

    Attributes
    ----------
    command:
        The extracted command string exactly as it appeared inside a fenced
        block or inline-code span in the plan's verification section.
    demonstrated:
        ``True`` when *command* appears as a substring in the collected
        walkthrough text; ``False`` otherwise.
    """

    command: str
    demonstrated: bool


# ---------------------------------------------------------------------------
# Internal helpers
# ---------------------------------------------------------------------------

# Matches a complete fenced code block: opening fence, content, closing fence.
# The content group (group 1) is everything between the fences.
# We use re.DOTALL so '.' matches newlines inside the fence body.
_FENCED_BLOCK_RE = re.compile(
    r"```[^\n]*\n(.*?)```",
    re.DOTALL,
)

# Matches a single backtick-delimited inline-code span.
# Group 1 is the content between the backticks.
_INLINE_CODE_RE = re.compile(r"`([^`]+)`")


def _commands_from_fenced(text: str) -> list[str]:
    """
    Extract non-empty, non-comment lines from all fenced code blocks in
    *text*.

    A comment line is any line whose first non-whitespace character is ``#``.
    Lines that are entirely whitespace after stripping are also skipped.
    """
    results: list[str] = []
    for m in _FENCED_BLOCK_RE.finditer(text):
        block_content = m.group(1)
        for line in block_content.splitlines():
            stripped = line.strip()
            if not stripped:
                continue
            if stripped.startswith("#"):
                continue
            results.append(stripped)
    return results


def _commands_from_inline(text: str) -> list[str]:
    """
    Extract inline-code spans that look like actual invokable commands.

    A bare path or directory reference (e.g. ``tests/fixtures/``) has no
    internal whitespace and is excluded — real shell commands almost always
    contain at least one space between the executable and its arguments
    (e.g. ``black --check app/``, ``pytest tests/ -v``).  This is a
    heuristic, not a guarantee: a genuine single-token command with no
    arguments (e.g. bare ``pytest``) would also be excluded, but that
    tradeoff avoids polluting the evidence check with directory/file
    references pulled from descriptive prose bullets.
    """
    results: list[str] = []
    for m in _INLINE_CODE_RE.finditer(text):
        content = m.group(1).strip()
        if content and " " in content:
            results.append(content)
    return results


def _contains_fenced_block(text: str) -> bool:
    """Return True when *text* contains at least one fenced code block."""
    return bool(_FENCED_BLOCK_RE.search(text))


def _deduplicate(items: list[str]) -> list[str]:
    """Return *items* with duplicates removed, preserving first-appearance order."""
    seen: set[str] = set()
    result: list[str] = []
    for item in items:
        if item not in seen:
            seen.add(item)
            result.append(item)
    return result


# ---------------------------------------------------------------------------
# Public API
# ---------------------------------------------------------------------------

def extract_verification_commands(plan: "ImplementationPlan | None") -> list[str]:
    """
    Extract verification command strings from *plan*.

    Parameters
    ----------
    plan:
        A parsed :class:`~meridian.parser.plan_parser.ImplementationPlan`, or
        ``None``.

    Returns
    -------
    list[str]
        Deduplicated list of command strings, preserving order of first
        appearance.  Returns ``[]`` when *plan* is ``None`` or when
        ``plan.verification_plan`` is empty.

    Notes
    -----
    For each string entry in ``plan.verification_plan``'s value lists:

    * If the entry contains a fenced code block, each non-empty
      non-comment line inside the fence becomes a separate candidate.
    * If the entry contains inline code whose content has at least one
      space, the backtick-wrapped content becomes a candidate.
    * Otherwise the entry is skipped (treated as plain prose or a bare
      path reference).

    When both fenced and inline code are present in the same entry, fenced
    extraction takes precedence and inline codes are ignored for that entry
    to avoid double-counting commands.
    """
    if plan is None or not plan.verification_plan:
        return []

    raw: list[str] = []
    for entries in plan.verification_plan.values():
        for entry in entries:
            if _contains_fenced_block(entry):
                raw.extend(_commands_from_fenced(entry))
            elif _INLINE_CODE_RE.search(entry):
                raw.extend(_commands_from_inline(entry))
            # else: plain prose — skip

    return _deduplicate([cmd for cmd in raw if cmd])


def collect_walkthrough_text(walkthrough: "Walkthrough | None") -> str:
    """
    Concatenate all raw text from *walkthrough* into one searchable string.

    Parameters
    ----------
    walkthrough:
        A parsed :class:`~meridian.parser.walkthrough_parser.Walkthrough`, or
        ``None``.

    Returns
    -------
    str
        A newline-joined string containing the walkthrough's title, intro,
        and the ``content_raw`` of every section and subsection.  Returns
        ``""`` when *walkthrough* is ``None``.
    """
    if walkthrough is None:
        return ""

    parts: list[str] = []

    if walkthrough.title:
        parts.append(walkthrough.title)
    if walkthrough.intro:
        parts.append(walkthrough.intro)

    for section in walkthrough.sections:
        if section.content_raw:
            parts.append(section.content_raw)
        for sub in section.subsections:
            if sub.content_raw:
                parts.append(sub.content_raw)

    return "\n".join(parts)


def check_verification_evidence(
    plan: "ImplementationPlan | None",
    walkthrough: "Walkthrough | None",
) -> list[EvidenceItem]:
    """
    Check each verification command from *plan* against *walkthrough*.

    Parameters
    ----------
    plan:
        Parsed implementation plan, or ``None``.
    walkthrough:
        Parsed walkthrough, or ``None``.

    Returns
    -------
    list[EvidenceItem]
        One :class:`EvidenceItem` per extracted command.  ``demonstrated``
        is ``True`` when the exact command string appears anywhere in the
        collected walkthrough text.  Returns ``[]`` when no commands can be
        extracted from *plan* — this is not an error condition.
    """
    commands = extract_verification_commands(plan)
    if not commands:
        return []

    wt_text = collect_walkthrough_text(walkthrough)

    return [
        EvidenceItem(command=cmd, demonstrated=(cmd in wt_text))
        for cmd in commands
    ]
