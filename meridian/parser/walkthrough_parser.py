"""
meridian/parser/walkthrough_parser.py
----------------------------------------
Parse an Antigravity-generated ``walkthrough.md`` file into a structured
Python object.

Only *parsing* is performed here — no LLM calls, no review logic.

Format
------
Antigravity walkthroughs follow this structure (all sections optional
except the title)::

    # Walkthrough - <title>

    Optional intro paragraph(s) here.

    ## 1. Section Title
    ### A. Subsection Title
    Body content — bullets, bold lead-ins, inline code, markdown links,
    fenced code blocks (preserved verbatim).

    ### B. Another Subsection
    ...

    ## 2. Another Section
    Direct body content with no lettered subsections.

Design notes
------------
- Follows the same conventions as ``plan_parser.py`` and ``task_parser.py``:
  markdown-it-py token walking, no hand-rolled regex except for heading-prefix
  extraction, ``_render_tokens_to_markdown`` for raw body preservation.
- Regex is used *only* for stripping the number/letter prefix from headings
  (e.g. ``"1. Title"`` → ``number="1", title="Title"``) — identical in scope
  to plan_parser's link regex restriction.

Dependencies
------------
- markdown-it-py  (already required by plan_parser).
- Standard library only beyond that.

Public API
----------
- ``WalkthroughSubsection`` — dataclass for a lettered (``### A.``) subsection.
- ``WalkthroughSection``    — dataclass for a numbered (``## 1.``) section.
- ``Walkthrough``           — top-level dataclass.
- ``parse_walkthrough(file_path)``  — read a file, return a ``Walkthrough``.
"""

from __future__ import annotations

import dataclasses
import json
import re
import sys

from markdown_it import MarkdownIt
from markdown_it.token import Token

# ---------------------------------------------------------------------------
# Data model
# ---------------------------------------------------------------------------


@dataclasses.dataclass
class WalkthroughSubsection:
    """
    A lettered subsection introduced by a ``### A. Title`` heading.

    Attributes
    ----------
    letter:
        The single uppercase letter prefix, e.g. ``"A"``.
    title:
        Heading text with the ``"A. "`` prefix stripped,
        e.g. ``"Provider Abstraction Layer"``.
    content_raw:
        Full raw markdown body of this subsection (bullets, bold lead-ins,
        fenced code blocks, markdown links) as a single string.  Fenced code
        blocks are preserved verbatim — their contents are not parsed further.
    """

    letter: str
    title: str
    content_raw: str


@dataclasses.dataclass
class WalkthroughSection:
    """
    A numbered top-level section introduced by a ``## 1. Title`` heading.

    Attributes
    ----------
    number:
        The numeric prefix as a string, e.g. ``"1"``.
    title:
        Heading text with the ``"1. "`` prefix stripped,
        e.g. ``"Phase 9 Hardening Milestones"``.
    subsections:
        Ordered list of :class:`WalkthroughSubsection` objects found inside
        this section.  Empty list when the section has no ``### Letter.``
        sub-headings.
    content_raw:
        Direct body content that appears *before the first* ``### Letter.``
        subsection (or the entirety of the body when no subsections exist).
        Empty string when the section contains only subsections with no
        leading direct content.
    """

    number: str
    title: str
    subsections: list[WalkthroughSubsection]
    content_raw: str


@dataclasses.dataclass
class Walkthrough:
    """Top-level structured representation of a ``walkthrough.md`` file."""

    title: str
    """
    Text after ``# Walkthrough -`` (or the full ``# …`` heading when the
    conventional prefix is absent).
    """

    intro: str
    """
    Raw text of any paragraph(s) that appear between the ``# …`` title and
    the first ``## …`` section heading.  Empty string when absent.
    """

    sections: list[WalkthroughSection]
    """Ordered list of numbered sections.  Empty list when none are found."""


# ---------------------------------------------------------------------------
# Heading-prefix regexes (the only regex usage in this module)
# ---------------------------------------------------------------------------

# Matches "1. Rest of title" or "12. Rest" — numbered section headings.
_NUMBERED_RE = re.compile(r"^(\d+)\.\s+(.+)$")

# Matches "A. Rest of title" — single-letter subsection headings.
_LETTERED_RE = re.compile(r"^([A-Za-z])\.\s+(.+)$")

# Matches "Walkthrough - Title" or "Walkthrough: Title" title prefixes.
_TITLE_PREFIX_RE = re.compile(r"^Walkthrough\s*[-:]\s*", re.IGNORECASE)


# ---------------------------------------------------------------------------
# Token helpers  (mirror plan_parser / task_parser conventions exactly)
# ---------------------------------------------------------------------------


def _extract_inline_text(inline_token: Token) -> str:
    """
    Collapse an ``inline`` token's children into a raw markdown string.

    Bold markers, backtick inline code, and markdown links are preserved so
    callers receive the original source text without losing formatting context.
    This is identical in intent to the same function in ``plan_parser.py``.
    """
    if inline_token.children is None:
        return inline_token.content or ""

    parts: list[str] = []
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
            link_href = str((child.attrs or {}).get("href", "")) if child.attrs else ""
        elif ct == "link_close":
            inside_link = False
            parts.append(f"[{''.join(link_text_buf)}]({link_href})")
        else:
            if child.content:
                parts.append(child.content)

    return "".join(parts)


def _render_tokens_to_markdown(tokens: list[Token]) -> str:
    """
    Re-serialise a flat list of tokens back to a *rough* markdown string.

    The goal is faithful preservation of fenced code blocks (byte-for-byte)
    and bullet text — not perfect round-trip markdown.  Mirrors the same
    function in ``plan_parser.py`` so code-block contents reach the caller
    exactly as Antigravity wrote them.

    Bug note (walkthrough-specific)
    --------------------------------
    ``plan_parser.py`` has an identical copy of this function that prepends
    ``"- "`` to *every* inline token unconditionally.  That copy is only ever
    called on token streams that are genuinely bullet-list-shaped
    (``description_raw`` inside change blocks), so the bug has never surfaced
    there.  Here, however, this function is also called on intro paragraph
    tokens where ``list_depth == 0``, which would corrupt clean prose with a
    fabricated bullet marker.  The fix below guards on ``list_depth > 0``
    before prepending the bullet prefix.  Do **not** backport this fix to
    ``plan_parser.py`` without first adding tests for its callers there.
    """
    parts: list[str] = []
    list_depth = 0

    for tok in tokens:
        t = tok.type
        if t == "fence":
            info = tok.info.strip() if tok.info else ""
            parts.append(f"```{info}\n{tok.content}```")
        elif t == "bullet_list_open":
            list_depth += 1
        elif t == "bullet_list_close":
            list_depth -= 1
        elif t == "inline":
            if list_depth > 0:
                # Inside a bullet list — prefix with the correct indentation.
                indent = "  " * max(list_depth - 1, 0)
                parts.append(f"{indent}- {tok.content}")
            else:
                # Plain paragraph (e.g. intro prose) — emit text as-is.
                # NOTE: plan_parser.py's copy of this function lacks this
                # guard; it is safe there only because its callers always
                # operate on genuinely bullet-shaped token streams.
                if tok.content.strip():
                    parts.append(tok.content)
        elif t in (
            "paragraph_open",
            "paragraph_close",
            "list_item_open",
            "list_item_close",
            "ordered_list_open",
            "ordered_list_close",
            "bullet_list_open",
            "bullet_list_close",
        ):
            pass  # structural tokens — already handled by list_depth tracking
        elif t == "html_block":
            parts.append(tok.content.rstrip())
        elif t == "code_block":
            parts.append(tok.content.rstrip())
        # hr, table, blockquote, etc. — skip silently.

    return "\n".join(p for p in parts if p)


# ---------------------------------------------------------------------------
# Heading-text extraction helper
# ---------------------------------------------------------------------------


def _heading_text_at(tokens: list[Token], i: int) -> tuple[str, int]:
    """
    Given that ``tokens[i]`` is a ``heading_open``, return
    ``(heading_text, new_index)`` where *new_index* advances past the
    matching ``heading_close``.

    Safe even when a ``heading_close`` token is absent (truncated stream).
    """
    j = i + 1
    if j < len(tokens) and tokens[j].type == "inline":
        text = _extract_inline_text(tokens[j]).strip()
        return text, j + 2  # skip inline + heading_close
    return "", j + 1


# ---------------------------------------------------------------------------
# Public API
# ---------------------------------------------------------------------------


def parse_walkthrough(file_path: str) -> Walkthrough:
    """
    Read *file_path* (path to a ``walkthrough.md`` file) and return a fully
    populated :class:`Walkthrough` dataclass.

    Missing or empty sections are represented as empty strings / lists —
    no exceptions are raised for absent optional content.

    Parameters
    ----------
    file_path:
        Filesystem path to the markdown file.

    Returns
    -------
    Walkthrough
        Structured representation of the walkthrough.
    """
    with open(file_path, encoding="utf-8-sig") as fh:
        source = fh.read()
    return _parse_source(source)


def _parse_source(source: str) -> Walkthrough:
    """
    Parse a markdown *source* string and return a :class:`Walkthrough`.

    Shared by :func:`parse_walkthrough` and the test suite so tests can pass
    inline strings directly without touching the filesystem.
    """
    md = MarkdownIt()
    tokens = md.parse(source.removeprefix("\ufeff"))

    # -----------------------------------------------------------------------
    # Pass 1 — extract the title from the first h1 heading.
    # -----------------------------------------------------------------------
    title = ""
    title_end_idx = 0  # token index immediately after the h1 block

    i = 0
    while i < len(tokens):
        tok = tokens[i]
        if tok.type == "heading_open" and tok.tag == "h1":
            raw_title, i = _heading_text_at(tokens, i)
            title = _TITLE_PREFIX_RE.sub("", raw_title).strip()
            title_end_idx = i
            break
        i += 1
    else:
        title_end_idx = 0

    # -----------------------------------------------------------------------
    # Pass 2 — walk tokens after the title, collecting intro and sections.
    # -----------------------------------------------------------------------
    intro_tokens: list[Token] = tokens[: max(0, title_end_idx - 3)]
    sections: list[WalkthroughSection] = []

    # State for the current numbered section.
    current_section: WalkthroughSection | None = None
    # Tokens that belong to the section's *direct* body (before first ###).
    section_direct_tokens: list[Token] = []
    # State for the current lettered subsection.
    current_sub: WalkthroughSubsection | None = None
    sub_tokens: list[Token] = []
    # Whether we have seen the first ## heading yet (controls intro capture).
    in_intro = True

    def _flush_subsection() -> None:
        """Commit the current subsection's accumulated tokens."""
        nonlocal current_sub, sub_tokens
        if current_sub is None:
            return
        current_sub.content_raw = _render_tokens_to_markdown(sub_tokens).strip()
        if current_section is not None:
            current_section.subsections.append(current_sub)
        current_sub = None
        sub_tokens = []

    def _flush_section() -> None:
        """Flush the current subsection then commit the current section."""
        nonlocal current_section, section_direct_tokens
        _flush_subsection()
        if current_section is None:
            return
        current_section.content_raw = _render_tokens_to_markdown(section_direct_tokens).strip()
        sections.append(current_section)
        current_section = None
        section_direct_tokens = []

    i = title_end_idx
    while i < len(tokens):
        tok = tokens[i]

        if tok.type == "heading_open":
            level = tok.tag
            heading_text, i = _heading_text_at(tokens, i)

            if level == "h1":
                # A second h1 — treated as a section boundary, not a title.
                # Fall through to the h2 branch logic by treating it as a
                # plain content token.  (Rare in practice — just don't crash.)
                if current_sub is not None:
                    sub_tokens.append(Token("inline", "", 0))
                    sub_tokens[-1].content = f"# {heading_text}"
                elif current_section is not None:
                    section_direct_tokens.append(Token("inline", "", 0))
                    section_direct_tokens[-1].content = f"# {heading_text}"
                continue

            elif level == "h2":
                _flush_section()
                in_intro = False
                m = _NUMBERED_RE.match(heading_text)
                if m:
                    number, sec_title = m.group(1), m.group(2).strip()
                else:
                    # Unnumbered h2 — use "" as number, full text as title.
                    number, sec_title = "", heading_text
                current_section = WalkthroughSection(
                    number=number,
                    title=sec_title,
                    subsections=[],
                    content_raw="",
                )
                continue

            elif level == "h3":
                # Could be a lettered subsection or an unnumbered one.
                _flush_subsection()
                m = _LETTERED_RE.match(heading_text)
                if m:
                    letter, sub_title = m.group(1).upper(), m.group(2).strip()
                else:
                    letter, sub_title = "", heading_text
                current_sub = WalkthroughSubsection(
                    letter=letter,
                    title=sub_title,
                    content_raw="",
                )
                continue

            else:
                # h4+ — treat heading text as ordinary inline content.
                synthetic = Token("inline", "", 0)
                synthetic.content = "#" * int(level[1]) + " " + heading_text
                if current_sub is not None:
                    sub_tokens.append(synthetic)
                elif current_section is not None:
                    section_direct_tokens.append(synthetic)
                elif in_intro:
                    intro_tokens.append(synthetic)
                continue

        # Non-heading token — route to the appropriate accumulator.
        if current_sub is not None:
            sub_tokens.append(tok)
        elif current_section is not None:
            section_direct_tokens.append(tok)
        elif in_intro:
            intro_tokens.append(tok)

        i += 1

    # Flush whatever is still open at end-of-stream.
    _flush_section()

    # Build the intro string from accumulated intro tokens.
    intro = _render_tokens_to_markdown(intro_tokens).strip()
    # Intro consists of paragraphs, not bullets — extract plain paragraph text.
    # If _render_tokens produces nothing (paragraphs have no list depth), fall
    # back to collecting inline text from paragraph tokens directly.
    if not intro:
        plain_parts: list[str] = []
        for tok in intro_tokens:
            if tok.type == "inline":
                plain_parts.append(_extract_inline_text(tok).strip())
        intro = "\n".join(p for p in plain_parts if p)

    return Walkthrough(title=title, intro=intro, sections=sections)


# ---------------------------------------------------------------------------
# CLI entry point
# ---------------------------------------------------------------------------

if __name__ == "__main__":
    if len(sys.argv) < 2:
        print("Usage: python walkthrough_parser.py <path/to/walkthrough.md>", file=sys.stderr)
        sys.exit(1)

    wt = parse_walkthrough(sys.argv[1])
    print(json.dumps(dataclasses.asdict(wt), indent=2))
