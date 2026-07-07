"""
meridian/parser/task_parser.py
--------------------------------
Parse an Antigravity-generated ``task.md`` checklist file into a structured
Python object.

Only *parsing* is performed here — no LLM calls, no review logic.

Format observed across real Antigravity conversations:

* Optional ``# Title`` heading at the top.
* Optional prose description paragraph after the title.
* Optional ``## Section`` headings that group task items.
* Task items are GitHub-flavoured checklist bullets with one of three status
  markers:

  - ``- [ ] …``  — pending (not started)
  - ``- [/] …``  — in-progress
  - ``- [x] …``  — done (case-insensitive; ``[X]`` also accepted)

* Items may be nested at any depth using standard Markdown indentation (two
  or four spaces per level).
* Bullet text may contain:

  - **Bold lead-ins** — ``**Label**: description``
  - Markdown links — ``[display](file:///path)``
  - Backtick inline code

  All of these are preserved verbatim in ``text`` — we do not strip them.

Dependencies
------------
- markdown-it-py  (already required by ``plan_parser``).
- Standard library only beyond that.

Public API
----------
- ``TaskStatus``          — Enum: ``PENDING``, ``IN_PROGRESS``, ``DONE``.
- ``TaskItem``            — Dataclass for a single checklist entry.
- ``TaskSection``         — Dataclass grouping items under a heading.
- ``TaskChecklist``       — Top-level dataclass returned by the parser.
- ``parse_task_checklist(file_path)`` — read a file, return a
  ``TaskChecklist``.
"""

from __future__ import annotations

import dataclasses
import json
import re
import sys
from enum import Enum
from typing import TYPE_CHECKING

from markdown_it import MarkdownIt
from markdown_it.token import Token


# ---------------------------------------------------------------------------
# Data model
# ---------------------------------------------------------------------------

class TaskStatus(str, Enum):
    """The execution state of a single checklist item."""

    PENDING = "pending"
    """``- [ ] …`` — not yet started."""

    IN_PROGRESS = "in_progress"
    """``- [/] …`` — actively being worked on."""

    DONE = "done"
    """``- [x] …`` / ``- [X] …`` — completed."""


@dataclasses.dataclass
class TaskItem:
    """A single checklist bullet, possibly with nested child items."""

    text: str
    """
    Raw text of the bullet after the status marker.  Bold markers, backtick
    code, and markdown links are preserved as-is — no further parsing.
    """

    status: TaskStatus
    """Execution state decoded from the ``[ ]`` / ``[/]`` / ``[x]`` marker."""

    depth: int
    """
    Nesting depth, 0-indexed.  Top-level items are depth 0; their immediate
    children are depth 1, and so on.
    """

    children: list["TaskItem"] = dataclasses.field(default_factory=list)
    """Directly nested child items (their ``depth`` is ``self.depth + 1``)."""


@dataclasses.dataclass
class TaskSection:
    """
    A named group of task items introduced by a ``## Heading``.

    When no ``##`` heading precedes the first item, a single section with
    ``title = ""`` (empty string) is used to hold those root-level items.
    """

    title: str
    """Heading text, or ``""`` for items that appear before any heading."""

    items: list[TaskItem] = dataclasses.field(default_factory=list)
    """Top-level (depth-0) items in this section.  Children live on items."""


@dataclasses.dataclass
class TaskChecklist:
    """Top-level structured representation of a ``task.md`` file."""

    title: str
    """
    Text of the ``# …`` heading, or ``""`` if no h1 is present.  Prose
    description lines between the title and the first task are not captured.
    """

    sections: list[TaskSection]
    """
    Ordered list of sections.  Always contains at least one entry (even if
    it is the empty-title root section).
    """

    @property
    def all_items_flat(self) -> list[TaskItem]:
        """
        Return every item across all sections in document order, flattened
        (children included, depth-first).
        """
        result: list[TaskItem] = []
        def _walk(items: list[TaskItem]) -> None:
            for item in items:
                result.append(item)
                _walk(item.children)
        for section in self.sections:
            _walk(section.items)
        return result

    @property
    def counts(self) -> dict[str, int]:
        """
        Summary count of items by status across the entire checklist.

        Returns a dict with keys ``"pending"``, ``"in_progress"``, ``"done"``
        and ``"total"``.
        """
        flat = self.all_items_flat
        result = {
            TaskStatus.PENDING.value: 0,
            TaskStatus.IN_PROGRESS.value: 0,
            TaskStatus.DONE.value: 0,
        }
        for item in flat:
            result[item.status.value] += 1
        result["total"] = len(flat)
        return result


# ---------------------------------------------------------------------------
# Internal helpers
# ---------------------------------------------------------------------------

# Matches the status marker in raw checklist bullet content.
# markdown-it strips the leading "- " but leaves the "[x] " prefix in the
# inline token's content.
_STATUS_RE = re.compile(r"^\[([xX /])\]\s*")

# Matches the markdown-it list_item_open token's "markup" or "info" that
# carries the raw source line — used to detect GFM task-list items.
# In practice we detect status from the inline content directly (simpler).


def _parse_status(marker: str) -> TaskStatus:
    """Map a single-character status marker to a :class:`TaskStatus`."""
    if marker in ("x", "X"):
        return TaskStatus.DONE
    if marker == "/":
        return TaskStatus.IN_PROGRESS
    return TaskStatus.PENDING  # " " or anything else


def _extract_inline_text(inline_token: Token) -> str:
    """
    Collapse an ``inline`` token's children into a raw markdown string.

    Bold markers, backtick code, and link URLs are preserved so that callers
    receive the source text without losing formatting context.
    """
    if inline_token.children is None:
        return inline_token.content or ""

    parts: list[str] = []
    # Track whether we are inside a link so we can reconstruct [text](url).
    link_text_buf: list[str] = []
    link_href = ""
    inside_link = False

    for child in inline_token.children:
        ct = child.type
        if ct == "text":
            if inside_link:
                link_text_buf.append(child.content)
            else:
                parts.append(child.content)
        elif ct == "softbreak":
            parts.append(" ")
        elif ct == "hardbreak":
            parts.append("\n")
        elif ct == "strong_open":
            parts.append("**")
        elif ct == "strong_close":
            parts.append("**")
        elif ct == "em_open":
            parts.append("*")
        elif ct == "em_close":
            parts.append("*")
        elif ct == "code_inline":
            parts.append(f"`{child.content}`")
        elif ct == "link_open":
            inside_link = True
            link_text_buf = []
            link_href = (child.attrs or {}).get("href", "") if child.attrs else ""
        elif ct == "link_close":
            inside_link = False
            parts.append(f"[{''.join(link_text_buf)}]({link_href})")
        else:
            if child.content:
                parts.append(child.content)

    return "".join(parts)


# ---------------------------------------------------------------------------
# Token-stream walking
# ---------------------------------------------------------------------------

def _extract_heading_text(tokens: list[Token], i: int) -> tuple[str, int]:
    """
    Given that ``tokens[i]`` is a ``heading_open``, extract the heading text
    from the following ``inline`` token.

    Returns ``(text, new_i)`` where ``new_i`` points past the
    ``heading_close``.
    """
    if i + 1 < len(tokens) and tokens[i + 1].type == "inline":
        text = _extract_inline_text(tokens[i + 1]).strip()
        return text, i + 3  # skip heading_open / inline / heading_close
    return "", i + 3


def _parse_checklist_items(tokens: list[Token]) -> list[TaskItem]:
    """
    Walk a flat token stream that starts *inside* a bullet list (i.e. the
    tokens already belong to one ``## Section`` or the root) and return a
    list of :class:`TaskItem` objects with children correctly nested.

    The depth is inferred from the ``level`` attribute that markdown-it
    attaches to every token.  A ``list_item_open`` at level N that is a task
    item (i.e. its following inline starts with ``[x]``, ``[/]``, or ``[ ]``)
    produces a :class:`TaskItem` at ``depth = N // 2``.

    Non-task bullets (no status marker) are skipped — they are treated as
    plain description content, not tracked items.
    """
    # Stack maps depth → parent TaskItem (or None for root).
    # Index 0 always represents the root level (depth 0).
    root_items: list[TaskItem] = []
    # depth_stack[d] = list that owns items at depth d
    depth_stack: dict[int, list[TaskItem]] = {0: root_items}

    i = 0
    current_item_depth: int | None = None

    while i < len(tokens):
        tok = tokens[i]

        if tok.type == "list_item_open":
            # markdown-it uses level to track nesting inside nested lists.
            # Each list_item_open level increments by 2 per nesting level
            # (bullet_list_open also has a level).  Depth = level // 2.
            raw_depth = tok.level
            depth = raw_depth // 2
            current_item_depth = depth
            i += 1
            continue

        if tok.type == "inline" and current_item_depth is not None:
            raw_content = _extract_inline_text(tok)
            m = _STATUS_RE.match(raw_content)
            if m:
                marker = m.group(1)
                text = raw_content[m.end():]
                status = _parse_status(marker)
                item = TaskItem(text=text, status=status, depth=current_item_depth)

                # Attach to the correct parent list.
                if current_item_depth == 0:
                    root_items.append(item)
                    depth_stack[0] = root_items
                else:
                    parent_depth = current_item_depth - 1
                    # Walk up until we find a parent level with items.
                    while parent_depth >= 0 and parent_depth not in depth_stack:
                        parent_depth -= 1
                    parent_list = depth_stack.get(parent_depth, root_items)
                    if parent_list:
                        parent_list[-1].children.append(item)
                    else:
                        # Orphaned deeper item — promote to root.
                        root_items.append(item)

                # Register this depth's child list for future children.
                depth_stack[current_item_depth] = (
                    item.children
                    if current_item_depth > 0
                    else root_items
                )
                # Point the *next* depth level at this item's children list.
                depth_stack[current_item_depth + 1] = item.children

            current_item_depth = None
            i += 1
            continue

        if tok.type == "list_item_close":
            current_item_depth = None
            i += 1
            continue

        i += 1

    return root_items


# ---------------------------------------------------------------------------
# Public API
# ---------------------------------------------------------------------------

def parse_task_checklist(file_path: str) -> TaskChecklist:
    """
    Read *file_path* (path to a ``task.md`` file) and return a fully
    populated :class:`TaskChecklist` dataclass.

    Missing sections, absent headings, and non-task bullets are all handled
    gracefully — no exceptions are raised for absent optional content.

    Parameters
    ----------
    file_path:
        Filesystem path to the markdown checklist file.

    Returns
    -------
    TaskChecklist
        Structured representation of the checklist.
    """
    with open(file_path, encoding="utf-8") as fh:
        source = fh.read()
    return _parse_source(source)


def _parse_source(source: str) -> TaskChecklist:
    """
    Parse a markdown *source* string and return a :class:`TaskChecklist`.

    Shared by :func:`parse_task_checklist` and the test suite.
    """
    md = MarkdownIt()
    tokens = md.parse(source)

    title = ""
    sections: list[TaskSection] = []
    current_section: TaskSection | None = None
    # Accumulate tokens between headings for item extraction.
    section_tokens: list[Token] = []

    def _flush_section() -> None:
        """Parse accumulated tokens into the current section, then clear."""
        nonlocal current_section, section_tokens
        if current_section is None:
            return
        items = _parse_checklist_items(section_tokens)
        current_section.items.extend(items)
        sections.append(current_section)
        current_section = None
        section_tokens = []

    i = 0
    while i < len(tokens):
        tok = tokens[i]

        if tok.type == "heading_open":
            level = tok.tag  # "h1", "h2", "h3", …
            heading_text, i = _extract_heading_text(tokens, i)

            if level == "h1" and not title:
                # First h1 becomes the checklist title.
                title = heading_text
            elif level in ("h2", "h3"):
                # A new named section — flush whatever we had before.
                _flush_section()
                current_section = TaskSection(title=heading_text)
            # h4+ ignored as section delimiters; their content goes into
            # the current section's token stream below.
            continue

        # Ensure we always have an active section to accumulate into.
        if current_section is None:
            current_section = TaskSection(title="")

        section_tokens.append(tok)
        i += 1

    # Flush any remaining tokens after the last heading.
    _flush_section()

    # If nothing produced any sections (completely empty file), return one
    # empty root section so the caller always gets a list.
    if not sections:
        sections = [TaskSection(title="")]

    return TaskChecklist(title=title, sections=sections)


# ---------------------------------------------------------------------------
# CLI entry point
# ---------------------------------------------------------------------------

if __name__ == "__main__":
    if len(sys.argv) < 2:
        print("Usage: python task_parser.py <path/to/task.md>", file=sys.stderr)
        sys.exit(1)

    checklist = parse_task_checklist(sys.argv[1])
    c = checklist.counts

    print(f"Title   : {checklist.title or '(none)'}")
    print(f"Sections: {len(checklist.sections)}")
    print(f"Items   : {c['total']} total  —  "
          f"{c['done']} done, "
          f"{c['in_progress']} in-progress, "
          f"{c['pending']} pending")
    print()

    for section in checklist.sections:
        header = section.title or "(root)"
        print(f"[{header}]")

        def _print_items(items: list[TaskItem], indent: int = 2) -> None:
            prefix = " " * indent
            for item in items:
                marker = {"done": "x", "in_progress": "/", "pending": " "}[item.status.value]
                print(f"{prefix}- [{marker}] {item.text}")
                if item.children:
                    _print_items(item.children, indent + 2)

        _print_items(section.items)
        print()
