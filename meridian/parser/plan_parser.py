"""
meridian/parser/plan_parser.py
-------------------------------
Parse an Antigravity-generated ``implementation_plan.md`` file into a
structured Python object.

Only *parsing* is performed here — no LLM calls, CLI wrappers, or review
logic of any kind.

Dependencies
------------
- markdown-it-py   (``pip install markdown-it-py``)
- Standard library only beyond that.

Public API
----------
- ``ImplementationPlan``  — top-level dataclass returned by the parser.
- ``ChangeBlock``         — one file-level change entry inside a category.
- ``parse_implementation_plan(file_path)`` — read a file and return an
  ``ImplementationPlan`` instance.
"""

from __future__ import annotations

import dataclasses
import json
import re
import sys
import urllib.parse
from typing import Literal

from markdown_it import MarkdownIt
from markdown_it.token import Token

# ---------------------------------------------------------------------------
# Data model
# ---------------------------------------------------------------------------


@dataclasses.dataclass
class ChangeBlock:
    """Represents a single ``#### [NEW]`` or ``#### [MODIFY]`` entry."""

    category: str
    """The ``### N. Category Name`` heading this block belongs to."""

    change_type: Literal["NEW", "MODIFY", "DELETE"]
    """Either ``"NEW"``, ``"MODIFY"``, or ``"DELETE"``."""

    filename: str
    """The display name extracted from the markdown link, e.g. ``"utils.py"``."""

    file_path: str
    """The raw URI string extracted from the markdown link, e.g. ``"file:///abs/path"``."""

    resolved_path: str
    """
    OS filesystem path derived from ``file_path`` via :func:`resolve_file_uri`.
    Suitable for use directly with ``open()`` or ``pathlib.Path`` on both
    Windows (``file:///c:/...`` → ``C:\\...``) and POSIX (``file:///abs/...`` →
    ``/abs/...``).  Empty string when ``file_path`` is not a ``file://`` URI.
    """

    description_raw: str
    """
    The full raw markdown text of the body that follows the ``####`` heading,
    up to (but not including) the next ``####`` heading.  Code blocks are
    preserved verbatim; no further parsing is attempted.
    """


@dataclasses.dataclass
class ImplementationPlan:
    """Top-level structured representation of an ``implementation_plan.md``."""

    title: str
    """Text after ``# Implementation Plan -`` (or the full ``# …`` heading)."""

    user_review_required: list[str]
    """
    Bullet strings collected from the ``## User Review Required`` blockquote.
    Bold lead-ins (``**X**:``) are preserved as-is in the text.
    """

    open_questions: list[str]
    """
    Bullet strings from ``## Open Questions``.
    Empty list when the section says "None. All constraints are clear." or is
    absent entirely.
    """

    proposed_changes: list[ChangeBlock]
    """All change blocks extracted from ``## Proposed Changes``."""

    verification_plan: dict[str, list[str]]
    """
    Keys are subsection names (e.g. ``"Automated Tests"``), values are lists
    of bullet / fenced-code strings found under each subsection.
    """


# ---------------------------------------------------------------------------
# Internal helpers
# ---------------------------------------------------------------------------

# Matches a markdown link of the form  [display](url)  anywhere on a line.
_LINK_RE = re.compile(r"\[([^\]]+)\]\(([^)]+)\)")

# Matches the change-type tag at the start of a level-4 heading.
_CHANGE_TYPE_RE = re.compile(r"\[(NEW|MODIFY|DELETE)\]", re.IGNORECASE)
_CHANGE_TYPES: dict[str, Literal["NEW", "MODIFY", "DELETE"]] = {
    "NEW": "NEW",
    "MODIFY": "MODIFY",
    "DELETE": "DELETE",
}

# Detects a Windows drive-letter at the start of the URL path component,
# e.g. "/c:/project/file.py" (urlparse leaves the leading slash).
_WINDOWS_PATH_RE = re.compile(r"^/[a-zA-Z]:/")


def resolve_file_uri(uri: str) -> str:
    """
    Convert a ``file:///...`` URI into a plain OS filesystem path.

    The conversion is **deterministic and OS-independent** — it does not rely
    on :func:`urllib.request.url2pathname` or ``nturl2path``, whose output
    changes depending on the host platform.

    Rules applied in order:

    1. If *uri* does not start with ``"file://"`` it is returned unchanged.
    2. The path component is extracted via :func:`urllib.parse.urlparse`.
    3. **Windows path** — detected when the path matches ``/[A-Za-z]:/``
       (a drive letter left with a leading ``/`` by ``urlparse``):

       * Strip the leading ``/``.
       * Percent-decode with :func:`urllib.parse.unquote`.
       * Convert every ``/`` to ``\\``.
       * Capitalise the drive letter.

       Example: ``file:///c:/my%20project/auth.py`` → ``C:\\my project\\auth.py``

    4. **POSIX path** — everything else:

       * Percent-decode with :func:`urllib.parse.unquote`.
       * Return with forward slashes unchanged.

       Example: ``file:///home/user/project/auth.py`` → ``/home/user/project/auth.py``

    Parameters
    ----------
    uri:
        A ``file:///...`` URI string, typically straight out of
        :attr:`ChangeBlock.file_path`.

    Returns
    -------
    str
        Filesystem path usable with ``open()`` or ``pathlib.Path``, or the
        original *uri* string if it is not a ``file://`` URI.
    """
    if not uri.startswith("file://"):
        return uri
    parsed = urllib.parse.urlparse(uri)
    raw_path = parsed.path  # e.g. "/c:/project/auth.py" or "/home/user/auth.py"
    if _WINDOWS_PATH_RE.match(raw_path):
        # Strip the spurious leading slash, decode, then use backslashes.
        no_leading = raw_path[1:]  # "c:/project/auth.py"
        decoded = urllib.parse.unquote(no_leading)  # percent-decode spaces etc.
        win_path = decoded.replace("/", "\\")  # "c:\project\auth.py"
        # Capitalise the drive letter for conventional Windows style.
        return win_path[0].upper() + win_path[1:]  # "C:\project\auth.py"
    # POSIX — just percent-decode, keep forward slashes.
    return urllib.parse.unquote(raw_path)


def _token_content(token: Token) -> str:
    """Return the raw ``content`` string of a token (or ``""`` if absent)."""
    return token.content or ""


def _render_tokens_to_markdown(tokens: list[Token]) -> str:
    """
    Re-serialise a flat list of tokens back to a *rough* markdown string.

    We only need this for ``description_raw`` — the goal is to preserve fenced
    code blocks and bullet text verbatim, not to produce perfect round-trip
    markdown.
    """
    parts: list[str] = []
    list_depth = 0

    for tok in tokens:
        t = tok.type
        if t == "fence":
            # Preserve the full fenced block including the opening/closing ```
            info = tok.info.strip() if tok.info else ""
            parts.append(f"```{info}\n{tok.content}```")
        elif t == "bullet_list_open":
            list_depth += 1
        elif t == "bullet_list_close":
            list_depth -= 1
        elif t == "list_item_open":
            pass  # bullet prefix added when we see inline content
        elif t == "list_item_close":
            pass
        elif t == "inline":
            indent = "  " * max(list_depth - 1, 0)
            parts.append(f"{indent}- {tok.content}")
        elif t in (
            "paragraph_open",
            "paragraph_close",
            "list_item_open",
            "list_item_close",
            "ordered_list_open",
            "ordered_list_close",
        ):
            pass  # structural tokens — ignore
        elif t == "html_block":
            parts.append(tok.content.rstrip())
        elif t == "code_block":
            parts.append(tok.content.rstrip())
        # Everything else (hr, table, …) — skip silently.

    return "\n".join(parts)


def _extract_inline_text(inline_token: Token) -> str:
    """
    Extract plain text from an *inline* token, collapsing child tokens into a
    single string.  Bold markers (``**``) are intentionally preserved so that
    callers receive the raw markdown string.
    """
    if inline_token.children is None:
        return inline_token.content or ""
    parts: list[str] = []
    for child in inline_token.children:
        ct = child.type
        if ct == "text":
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
            # href stored in attrs
            href = ""
            if child.attrs:
                href = str(child.attrs.get("href", ""))
            parts.append("[")
            parts.append(href)  # will be overridden by link_close text join
        elif ct == "link_close":
            parts.append("]")
        else:
            if child.content:
                parts.append(child.content)
    return "".join(parts)


# ---------------------------------------------------------------------------
# Section splitter
# ---------------------------------------------------------------------------

_H2_TITLES = {
    "User Review Required",
    "Open Questions",
    "Proposed Changes",
    "Verification Plan",
}


def _split_into_sections(tokens: list[Token]) -> dict[str, list[Token]]:
    """
    Walk the top-level token list and split it into named sections keyed by
    the heading text.  The special key ``"__title__"`` holds the ``# …``
    heading token.  Tokens before any heading go into ``"__preamble__"``.

    Only h1 and h2 headings are used as section delimiters.
    """
    sections: dict[str, list[Token]] = {"__title__": [], "__preamble__": []}
    current_key = "__preamble__"

    i = 0
    while i < len(tokens):
        tok = tokens[i]
        if tok.type == "heading_open":
            level = tok.tag  # "h1", "h2", "h3", …
            # The next token should be an inline with the heading text.
            if i + 1 < len(tokens) and tokens[i + 1].type == "inline":
                heading_text = _extract_inline_text(tokens[i + 1]).strip()
                if level == "h1":
                    current_key = "__title__"
                    sections[current_key] = [tokens[i + 1]]
                    i += 3  # skip heading_open, inline, heading_close
                    current_key = "__preamble__"
                    continue
                elif level == "h2" and heading_text in _H2_TITLES:
                    current_key = heading_text
                    sections.setdefault(current_key, [])
                    i += 3  # skip heading_open, inline, heading_close
                    continue
        sections.setdefault(current_key, []).append(tok)
        i += 1

    return sections


# ---------------------------------------------------------------------------
# Section parsers
# ---------------------------------------------------------------------------


def _parse_title(title_tokens: list[Token]) -> str:
    """Extract the plan title from the ``# …`` heading inline token."""
    if not title_tokens:
        return ""
    raw = _extract_inline_text(title_tokens[0]).strip()
    # Strip the conventional prefix "Implementation Plan - " or "Implementation Plan:"
    for prefix in (
        "Implementation Plan - ",
        "Implementation Plan: ",
        "Implementation Plan -",
        "Implementation Plan:",
    ):
        if raw.startswith(prefix):
            return raw[len(prefix) :].strip()
    return raw


def _parse_bullet_list(tokens: list[Token]) -> list[str]:
    """
    Collect the content of every ``inline`` token that is the child of a
    list-item.  Returns a flat list of strings (one per bullet, including
    nested bullets).
    """
    bullets: list[str] = []
    inside_item = False
    depth = 0

    for tok in tokens:
        if tok.type == "list_item_open":
            inside_item = True
            depth += 1
        elif tok.type == "list_item_close":
            inside_item = False
            depth -= 1
        elif tok.type == "inline" and inside_item:
            text = _extract_inline_text(tok).strip()
            if text:
                bullets.append(text)
    return bullets


def _parse_user_review(tokens: list[Token]) -> list[str]:
    """
    Parse the ``## User Review Required`` section.

    The section body is expected to be a blockquote containing a bullet list.
    We extract the bullet strings directly from any ``inline`` token that
    appears inside a ``list_item``, regardless of nesting depth.
    """
    bullets: list[str] = []
    inside_item = False

    for tok in tokens:
        if tok.type == "list_item_open":
            inside_item = True
        elif tok.type == "list_item_close":
            inside_item = False
        elif tok.type == "inline" and inside_item:
            text = _extract_inline_text(tok).strip()
            if text:
                bullets.append(text)
    return bullets


def _parse_open_questions(tokens: list[Token]) -> list[str]:
    """
    Parse the ``## Open Questions`` section.

    Returns an empty list when the content is the sentinel phrase
    "None. All constraints are clear." or when the section is absent.
    """
    # Check for the "none" sentinel in any paragraph inline token.
    for tok in tokens:
        if tok.type == "inline":
            text = _extract_inline_text(tok).strip()
            if "none" in text.lower() and "clear" in text.lower():
                return []

    return _parse_bullet_list(tokens)


def _parse_proposed_changes(tokens: list[Token]) -> list[ChangeBlock]:
    """
    Parse the ``## Proposed Changes`` section into a list of
    :class:`ChangeBlock` objects.

    Structure expected::

        ### 1. Category Name
        #### [NEW] [filename](file:///path)
        - bullet …
        - bullet …
        #### [MODIFY] [filename](file:///path)
        - bullet …

    h3 headings establish the current *category*; h4 headings start a new
    :class:`ChangeBlock`.  Tokens between two h4 headings (or between the
    last h4 and the next h3/end) are captured as ``description_raw``.
    """
    blocks: list[ChangeBlock] = []
    current_category = ""
    current_change_type: Literal["NEW", "MODIFY", "DELETE"] | None = None
    current_filename = ""
    current_file_path = ""
    current_resolved_path = ""
    body_tokens: list[Token] = []

    def _flush() -> None:
        """Commit the accumulated body tokens as a new ChangeBlock."""
        nonlocal body_tokens
        if current_change_type is None:
            body_tokens = []
            return
        raw = _render_tokens_to_markdown(body_tokens).strip()
        blocks.append(
            ChangeBlock(
                category=current_category,
                change_type=current_change_type,
                filename=current_filename,
                file_path=current_file_path,
                resolved_path=current_resolved_path,
                description_raw=raw,
            )
        )
        body_tokens = []

    i = 0
    while i < len(tokens):
        tok = tokens[i]

        if tok.type == "heading_open":
            level = tok.tag
            inline_tok = tokens[i + 1] if i + 1 < len(tokens) else None
            heading_text = _extract_inline_text(inline_tok).strip() if inline_tok else ""
            i += 3  # skip heading_open / inline / heading_close

            if level == "h3":
                _flush()
                current_change_type = None
                # Strip optional leading "N. " numbering.
                current_category = re.sub(r"^\d+\.\s*", "", heading_text).strip()

            elif level == "h4":
                _flush()
                # Determine change type.
                m_type = _CHANGE_TYPE_RE.search(heading_text)
                if m_type:
                    raw_type = m_type.group(1).upper()
                    current_change_type = _CHANGE_TYPES.get(raw_type)
                else:
                    current_change_type = None  # unrecognised — skip body

                # Extract filename + path from the markdown link.
                m_link = _LINK_RE.search(heading_text)
                if m_link:
                    current_filename = m_link.group(1).strip()
                    current_file_path = m_link.group(2).strip()
                else:
                    current_filename = heading_text
                    current_file_path = ""
                current_resolved_path = resolve_file_uri(current_file_path)

            continue  # heading tokens already advanced

        body_tokens.append(tok)
        i += 1

    _flush()  # commit the last block
    return blocks


def _parse_verification_plan(tokens: list[Token]) -> dict[str, list[str]]:
    """
    Parse the ``## Verification Plan`` section.

    Returns a dict mapping each ``### Subsection`` name to a list of bullet /
    fenced-code strings found under it.
    """
    result: dict[str, list[str]] = {}
    current_sub = ""
    inside_item = False

    i = 0
    while i < len(tokens):
        tok = tokens[i]

        if tok.type == "heading_open" and tok.tag == "h3":
            inline_tok = tokens[i + 1] if i + 1 < len(tokens) else None
            current_sub = _extract_inline_text(inline_tok).strip() if inline_tok else ""
            result.setdefault(current_sub, [])
            i += 3
            continue

        if current_sub or tok.type in ("fence", "inline", "list_item_open"):
            current_sub = current_sub or "General"
            result.setdefault(current_sub, [])
            if tok.type == "list_item_open":
                inside_item = True
            elif tok.type == "list_item_close":
                inside_item = False
            elif tok.type == "inline" and (inside_item or "`" in tok.content):
                text = _extract_inline_text(tok).strip()
                if text:
                    result[current_sub].append(text)
            elif tok.type == "fence":
                info = tok.info.strip() if tok.info else ""
                result[current_sub].append(f"```{info}\n{tok.content}```")

        i += 1

    return result


# ---------------------------------------------------------------------------
# Public API
# ---------------------------------------------------------------------------


def parse_implementation_plan(file_path: str) -> ImplementationPlan:
    """
    Read *file_path* (a path to an ``implementation_plan.md`` file) and return
    a fully populated :class:`ImplementationPlan` dataclass.

    Missing or empty sections are returned as empty lists / dicts — no
    exceptions are raised for absent optional content.

    Parameters
    ----------
    file_path:
        Filesystem path to the markdown file to parse.

    Returns
    -------
    ImplementationPlan
        Structured representation of the file's contents.
    """
    with open(file_path, encoding="utf-8-sig") as fh:
        source = fh.read()

    return _parse_source(source)


def _parse_source(source: str) -> ImplementationPlan:
    """
    Parse a markdown *source* string and return an :class:`ImplementationPlan`.

    This is the internal implementation shared by :func:`parse_implementation_plan`
    and the test suite (which can pass inline strings directly).
    """
    md = MarkdownIt()
    tokens = md.parse(source.removeprefix("\ufeff"))

    sections = _split_into_sections(tokens)

    title = _parse_title(sections.get("__title__", []))
    user_review = _parse_user_review(sections.get("User Review Required", []))
    open_questions = _parse_open_questions(sections.get("Open Questions", []))
    proposed_changes = _parse_proposed_changes(sections.get("Proposed Changes", []))
    verification_plan = _parse_verification_plan(
        [
            t
            for k, v in sections.items()
            if k.casefold() in ("verification plan", "verification", "testing")
            for t in v
        ]
    )

    return ImplementationPlan(
        title=title,
        user_review_required=user_review,
        open_questions=open_questions,
        proposed_changes=proposed_changes,
        verification_plan=verification_plan,
    )


# ---------------------------------------------------------------------------
# CLI entry point
# ---------------------------------------------------------------------------

if __name__ == "__main__":
    if len(sys.argv) < 2:
        print("Usage: python plan_parser.py <path/to/implementation_plan.md>", file=sys.stderr)
        sys.exit(1)

    plan = parse_implementation_plan(sys.argv[1])
    print(json.dumps(dataclasses.asdict(plan), indent=2))
