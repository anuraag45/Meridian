"""Classify untrusted verification text. No execution or attestation."""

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
    command: str
    demonstrated: bool  # Legacy presence flag only. Never proof of execution.
    state: str = "absent"
    lines: tuple[int, ...] = ()
    contradictory: bool = False
    suspicious: bool = False
    execution_verified: bool = False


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
        block_content = join_lines(m.group(1))
        for line in block_content.splitlines():
            stripped = line.strip()
            if not stripped:
                continue
            if stripped.startswith("#"):
                continue
            results.append(stripped.removeprefix("$ "))
    return results


def _commands_from_inline(text: str) -> list[str]:
    """
    Extract inline-code spans that look like actual invokable commands.

    A bare path or directory reference (e.g. ``tests/fixtures/``) has no
    internal whitespace and is excluded — real shell commands almost always
    contain at least one space between the executable and its arguments
    (e.g. ``black --check app/``, ``pytest tests/ -v``).  This is a
    heuristic with an exception for common standalone test runners.
    """
    results: list[str] = []
    for m in _INLINE_CODE_RE.finditer(join_lines(text)):
        content = m.group(1).strip()
        if " " in content or content in {"pytest", "ctest", "tox"}:
            results.append(content)
    return results


def _contains_fenced_block(text: str) -> bool:
    """Return True when *text* contains at least one fenced code block."""
    return bool(_FENCED_BLOCK_RE.search(text))


def _extract_commands_from_entry(entry: str) -> list[str]:
    """Extract commands from a single raw verification plan entry string."""
    if _contains_fenced_block(entry):
        return _commands_from_fenced(entry)
    elif _INLINE_CODE_RE.search(entry):
        return _commands_from_inline(entry)
    return []


def _deduplicate(items: list[str]) -> list[str]:
    """Return *items* with duplicates removed, preserving first-appearance order."""
    seen: set[str] = set()
    result: list[str] = []
    for item in items:
        if item not in seen:
            seen.add(item)
            result.append(item)
    return result


def join_lines(text: str) -> str:
    return re.sub(r"(?<![ \t])[ \t]+[\\^][ \t]*\r?\n[ \t]*", " ", text)


DENIAL = re.compile(
    r"\b(?:never|not|no|didn['’]t|wasn['’]t|haven['’]t|couldn['’]t|unable to|skipped|unrun|without running)\b",
    re.I,
)
OUTPUT = re.compile(
    r"\b(?:\d+ (?:passed|failed|errors?)|exit (?:code )?\d+|PASS|FAIL|OK|FAILED|ERROR)\b", re.I
)
FAILURE = re.compile(
    r"\b(?:[1-9]\d* (?:failed|errors?)|exit (?:code )?[1-9]\d*|fail(?:ed|ure)?|error)\b", re.I
)


def classify(cmd: str, text: str) -> EvidenceItem:
    result = EvidenceItem(cmd, False)
    if not cmd or not text:
        return result
    pattern = re.compile(r"(?<![\w./\\-])" + re.escape(cmd) + r"(?=$|[\s\x60,!?;:)]+|\.(?:\s|$))")
    states, refs = set(), []
    rows = text.splitlines()
    example = False
    success_claim = False
    for i, raw in enumerate(rows):
        line = raw.strip()
        if re.search(
            r"\b(example|sample|hypothetical|illustration|mock|fabricated|simulated|fake)\b",
            line,
            re.I,
        ):
            example = True
        elif not line or line.startswith("#"):
            example = False
        if cmd not in line:
            continue
        if len(line) > 8192 or line.count(cmd) > 32:
            result.suspicious = True
            continue
        for match in pattern.finditer(line):
            before, after = line[: match.start()], line[match.end() :]
            if (
                re.match(r"\s+(?:-|/|[.\w]+[/\\.]|&&|\|)", after)
                or (
                    re.match(r"\s+\w", after)
                    and not re.match(
                        r"\s+(?:was|is|has|had|did|failed|passed|succeeded|ran|returned|completed|with|and|for|to|not|should|must|exit|\d+)\b",
                        after,
                        re.I,
                    )
                )
                or re.search(r"(?:python\d* -m|echo|sudo)\s+$", before)
            ):
                continue
            clause = (
                re.split(r"[;.!?] |\bbut\b", before)[-1]
                + " "
                + re.split(r"[;.!?] |\bbut\b", after)[0]
            )
            next_line = rows[i + 1].strip() if i + 1 < len(rows) else ""
            output = (
                next_line
                if OUTPUT.search(next_line)
                and not next_line.startswith(("$", "#"))
                and cmd not in next_line
                else ""
            )
            detail = clause + " " + output
            if re.search(
                r"\b(?:0 passed|0 tests|no tests ran|placeholder|simulated|fake|fabricated)\b",
                detail,
                re.I,
            ):
                result.suspicious = True
            if example or line.startswith(">"):
                state = "mentioned"
                result.suspicious = True
            elif DENIAL.search(
                re.sub(r"\bno (?:issues|errors|failures)\b", "", clause, flags=re.I)
            ):
                state = "denied"
            elif re.search(
                r"\b(should|would|could|please|recommend\w*|will|must|todo|try|plan to|need to)\b|^[-* ]*run\b",
                clause,
                re.I,
            ):
                state = "recommended"
            elif FAILURE.search(re.sub(r"\b0 (failed|errors?)\b", "", detail, flags=re.I)):
                state = "failed"
            elif output or re.search(r"\b(\d+ passed|exit (code )?0)\b", clause, re.I):
                state = "output_supplied"
            elif re.search(
                r"\b(ran|executed|passed|succeeded|completed|invoked)\b", clause, re.I
            ) or before.endswith("$ "):
                state = "claimed"
            else:
                state = "mentioned"
            if state == "claimed" and re.search(r"\b(passed|succeeded)\b", clause, re.I):
                success_claim = True
            states.add(state)
            if len(refs) < 32 and i + 1 not in refs:
                refs.append(i + 1)
    result.lines = tuple(refs)
    result.demonstrated = bool(states)
    result.contradictory = bool(
        ("denied" in states and states & {"claimed", "output_supplied", "failed"})
        or ("failed" in states and ("output_supplied" in states or success_claim))
    )
    result.suspicious |= result.contradictory
    result.state = next(
        (
            s
            for s in ("failed", "denied", "output_supplied", "claimed", "recommended", "mentioned")
            if s in states
        ),
        "absent",
    )
    return result


def _is_demonstrated(cmd: str, wt_text: str) -> bool:
    """Whether a non-conflicting output example was supplied. No execution proof."""
    item = classify(cmd, join_lines(wt_text))
    return item.state == "output_supplied" and not item.suspicious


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
            raw.extend(_extract_commands_from_entry(entry))

    return _deduplicate([cmd for cmd in raw if cmd])


def find_unparseable_entries(plan: "ImplementationPlan | None") -> list[str]:
    """
    Return raw text of verification_plan entries containing 3+ backticks
    from which zero verification commands could be extracted.

    Parameters
    ----------
    plan:
        Parsed implementation plan, or ``None``.

    Returns
    -------
    list[str]
        Raw entry text strings for any entry with 3+ backticks yielding zero
        extracted commands.
    """
    if plan is None or not plan.verification_plan:
        return []

    unparseable: list[str] = []
    for entries in plan.verification_plan.values():
        for entry in entries:
            cmds = _extract_commands_from_entry(entry)
            if entry.count("`") >= 3 and not cmds:
                unparseable.append(entry)

    return _deduplicate(unparseable)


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
        is ``True`` when the command appears with a valid boundary character in
        the collected walkthrough text.  Returns ``[]`` when no commands can be
        extracted from *plan* — this is not an error condition.
    """
    commands = extract_verification_commands(plan)
    if not commands:
        return []

    wt_text = collect_walkthrough_text(walkthrough)

    wt_text = join_lines(wt_text)
    return [classify(cmd, wt_text) for cmd in commands]
