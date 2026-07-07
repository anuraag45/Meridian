"""
meridian/parser/test_walkthrough_parser.py
--------------------------------------------
Pytest unit tests for ``walkthrough_parser._parse_source``.

All sample markdown strings are defined inline — no external files required.
The sample is modelled on real Antigravity walkthrough structure: title,
optional intro, numbered sections, lettered subsections, fenced code blocks,
and markdown links in body text.

Run with::

    pytest meridian/parser/test_walkthrough_parser.py -v
"""

from __future__ import annotations

import dataclasses
import json

import pytest

from meridian.parser.walkthrough_parser import (
    Walkthrough,
    WalkthroughSection,
    WalkthroughSubsection,
    _parse_source,
)


# ---------------------------------------------------------------------------
# Inline sample markdown fixtures
# ---------------------------------------------------------------------------

# Full walkthrough: title + intro + two sections.
# Section 1 has two lettered subsections (including a ```json fenced block).
# Section 2 has direct content only (including a ```text fenced block showing
# pytest output), no lettered subsections.
FULL_WALKTHROUGH_MD = """\
# Walkthrough - Phase 9 Hardening

This walkthrough documents the completed hardening work for Phase 9.
It covers provider abstraction, prompt registry, and test validation.

## 1. Core Infrastructure Changes

### A. Provider Abstraction Layer

Implemented a unified provider base class.

- **Base class**: [base.py](file:///c:/project/providers/base.py) defines the contract.
- **Claude adapter**: `ClaudeProvider` wraps the Anthropic SDK.
- **OpenAI adapter**: `OpenAIProvider` wraps the OpenAI SDK.

Configuration snapshot:

```json
{
  "default_provider": "claude",
  "claude": { "model": "claude-3-5-sonnet-20241022" },
  "openai": { "model": "gpt-4o" }
}
```

### B. Prompt Registry & Hashing

All prompts are now registered centrally with SHA-256 content hashes.

- Prompts stored in [registry.py](file:///c:/project/prompts/registry.py).
- Hash is computed on load and stored alongside the prompt version.
- Registry is read-only at runtime — mutations raise `RegistryLockError`.

## 2. Test Results

All 142 tests pass. Full pytest output:

```text
============================= test session starts =============================
platform win32 -- Python 3.14.0, pytest-9.1.1
collected 142 items

tests/unit/test_providers.py ....................           [ 14%]
tests/unit/test_registry.py .......................         [ 30%]
tests/integration/test_pipeline.py ....................     [100%]

============================== 142 passed in 3.42s ============================
```

- No regressions introduced.
- Coverage at 91% across the `meridian/` package.
"""

# Minimal: title only, no intro, no sections.
TITLE_ONLY_MD = """\
# Walkthrough - Minimal Run
"""

# No title prefix — h1 text is returned verbatim.
NO_PREFIX_MD = """\
# My Custom Walkthrough Title

Some intro text.

## 1. Only Section

Content here.
"""

# Walkthrough with no intro paragraph between title and first section.
NO_INTRO_MD = """\
# Walkthrough - Fast Deploy

## 1. Deployment Steps

- Ran `docker compose up -d`.
- Confirmed all containers healthy.
"""

# Section with both direct content AND lettered subsections.
MIXED_SECTION_MD = """\
# Walkthrough - Mixed Content

## 1. Mixed Section

This text appears before any subsection.

### A. Sub One

Body of sub one.

### B. Sub Two

Body of sub two.
"""


# ---------------------------------------------------------------------------
# TestTitleExtraction
# ---------------------------------------------------------------------------

class TestTitleExtraction:
    """Title is stripped of the 'Walkthrough - ' prefix."""

    def test_full_prefix_stripped(self):
        wt = _parse_source(FULL_WALKTHROUGH_MD)
        assert wt.title == "Phase 9 Hardening"

    def test_minimal_title(self):
        wt = _parse_source(TITLE_ONLY_MD)
        assert wt.title == "Minimal Run"

    def test_no_prefix_returns_full_heading(self):
        wt = _parse_source(NO_PREFIX_MD)
        assert wt.title == "My Custom Walkthrough Title"

    def test_empty_source_gives_empty_title(self):
        wt = _parse_source("")
        assert wt.title == ""


# ---------------------------------------------------------------------------
# TestIntroExtraction
# ---------------------------------------------------------------------------

class TestIntroExtraction:
    """Intro paragraph(s) between h1 and first ## are captured."""

    def test_intro_present(self):
        wt = _parse_source(FULL_WALKTHROUGH_MD)
        assert wt.intro != ""
        # Both sentences of the intro should appear.
        assert "Phase 9" in wt.intro
        assert "provider abstraction" in wt.intro

    def test_no_intro_when_section_immediately_follows(self):
        wt = _parse_source(NO_INTRO_MD)
        assert wt.intro == ""

    def test_no_intro_when_title_only(self):
        wt = _parse_source(TITLE_ONLY_MD)
        assert wt.intro == ""

    def test_empty_source_gives_empty_intro(self):
        wt = _parse_source("")
        assert wt.intro == ""

    def test_intro_has_no_fabricated_bullet_markers(self):
        # Regression test for the _render_tokens_to_markdown bug where
        # list_depth==0 inline tokens were incorrectly prefixed with "- ",
        # turning plain intro prose into spurious bullet list items.
        wt = _parse_source(FULL_WALKTHROUGH_MD)
        assert not wt.intro.startswith("- "), (
            "intro must not start with a bullet marker ('- '); "
            f"got: {wt.intro[:60]!r}"
        )
        assert "\n- " not in wt.intro, (
            "intro must contain no fabricated bullet markers ('\\n- '); "
            f"got: {wt.intro!r}"
        )


# ---------------------------------------------------------------------------
# TestSectionParsing
# ---------------------------------------------------------------------------

class TestSectionParsing:
    """Numbered ## sections are correctly extracted."""

    @pytest.fixture(scope="class")
    @classmethod
    def wt(cls) -> Walkthrough:
        return _parse_source(FULL_WALKTHROUGH_MD)

    def test_section_count(self, wt):
        assert len(wt.sections) == 2

    def test_section_numbers(self, wt):
        assert wt.sections[0].number == "1"
        assert wt.sections[1].number == "2"

    def test_section_titles(self, wt):
        assert wt.sections[0].title == "Core Infrastructure Changes"
        assert wt.sections[1].title == "Test Results"

    def test_numbering_prefix_absent_from_title(self, wt):
        # "1." and "2." must not appear in the title strings.
        for section in wt.sections:
            assert not section.title.startswith(section.number + ".")

    def test_numbered_heading_parses_number_correctly(self):
        # NO_PREFIX_MD has "## 1. Only Section" — a numbered heading.
        wt2 = _parse_source(NO_PREFIX_MD)
        assert len(wt2.sections) == 1
        assert wt2.sections[0].number == "1"
        assert wt2.sections[0].title == "Only Section"

    def test_unnumbered_heading_gets_empty_number(self):
        # A plain ## heading without "N. " prefix should yield number="".
        md = "# Walkthrough - Test\n\n## Unnumbered Section\n\nContent.\n"
        wt2 = _parse_source(md)
        assert len(wt2.sections) == 1
        assert wt2.sections[0].number == ""
        assert wt2.sections[0].title == "Unnumbered Section"


# ---------------------------------------------------------------------------
# TestSubsectionParsing
# ---------------------------------------------------------------------------

class TestSubsectionParsing:
    """Lettered ### subsections are correctly extracted."""

    @pytest.fixture(scope="class")
    @classmethod
    def wt(cls) -> Walkthrough:
        return _parse_source(FULL_WALKTHROUGH_MD)

    def test_section_1_has_two_subsections(self, wt):
        assert len(wt.sections[0].subsections) == 2

    def test_section_2_has_no_subsections(self, wt):
        assert len(wt.sections[1].subsections) == 0

    def test_subsection_letters(self, wt):
        subs = wt.sections[0].subsections
        assert subs[0].letter == "A"
        assert subs[1].letter == "B"

    def test_subsection_titles(self, wt):
        subs = wt.sections[0].subsections
        assert subs[0].title == "Provider Abstraction Layer"
        assert subs[1].title == "Prompt Registry & Hashing"

    def test_letter_prefix_absent_from_title(self, wt):
        for sub in wt.sections[0].subsections:
            assert not sub.title.startswith(sub.letter + ".")

    def test_mixed_section_direct_content_and_subsections(self):
        wt2 = _parse_source(MIXED_SECTION_MD)
        sec = wt2.sections[0]
        assert len(sec.subsections) == 2
        # Direct content before first ### should be captured.
        assert "before any subsection" in sec.content_raw
        # Subsection bodies should be in their own content_raw.
        assert "sub one" in sec.subsections[0].content_raw
        assert "sub two" in sec.subsections[1].content_raw


# ---------------------------------------------------------------------------
# TestFencedCodeBlockPreservation
# ---------------------------------------------------------------------------

class TestFencedCodeBlockPreservation:
    """Fenced code blocks are preserved verbatim inside content_raw."""

    @pytest.fixture(scope="class")
    @classmethod
    def wt(cls) -> Walkthrough:
        return _parse_source(FULL_WALKTHROUGH_MD)

    def test_json_fence_in_subsection_a(self, wt):
        sub_a = wt.sections[0].subsections[0]
        assert "```json" in sub_a.content_raw
        # Internal JSON content must be intact.
        assert '"default_provider"' in sub_a.content_raw
        assert '"claude-3-5-sonnet-20241022"' in sub_a.content_raw

    def test_text_fence_in_section_2(self, wt):
        sec2 = wt.sections[1]
        assert "```text" in sec2.content_raw
        # Pytest summary line must survive verbatim.
        assert "142 passed in 3.42s" in sec2.content_raw
        assert "============================= test session starts" in sec2.content_raw

    def test_fence_info_string_preserved(self, wt):
        # The language specifier after the backticks must be present.
        sub_a = wt.sections[0].subsections[0]
        assert sub_a.content_raw.startswith("```json") or "```json" in sub_a.content_raw

    def test_section_without_fence_has_no_backtick_block(self, wt):
        sub_b = wt.sections[0].subsections[1]
        # Sub B has no fenced block — no triple-backtick in its content.
        assert "```" not in sub_b.content_raw


# ---------------------------------------------------------------------------
# TestMarkdownLinkPreservation
# ---------------------------------------------------------------------------

class TestMarkdownLinkPreservation:
    """Markdown links inside body content are preserved verbatim."""

    @pytest.fixture(scope="class")
    @classmethod
    def wt(cls) -> Walkthrough:
        return _parse_source(FULL_WALKTHROUGH_MD)

    def test_file_uri_link_in_subsection_a(self, wt):
        sub_a = wt.sections[0].subsections[0]
        assert "[base.py](file:///c:/project/providers/base.py)" in sub_a.content_raw

    def test_file_uri_link_in_subsection_b(self, wt):
        sub_b = wt.sections[0].subsections[1]
        assert "[registry.py](file:///c:/project/prompts/registry.py)" in sub_b.content_raw

    def test_link_display_text_intact(self, wt):
        sub_a = wt.sections[0].subsections[0]
        assert "base.py" in sub_a.content_raw
        assert "ClaudeProvider" in sub_a.content_raw


# ---------------------------------------------------------------------------
# TestDirectSectionContent (section with no lettered subsections)
# ---------------------------------------------------------------------------

class TestDirectSectionContent:
    """Sections with no ### subsections populate content_raw directly."""

    @pytest.fixture(scope="class")
    @classmethod
    def wt(cls) -> Walkthrough:
        return _parse_source(FULL_WALKTHROUGH_MD)

    def test_section_2_content_raw_non_empty(self, wt):
        assert wt.sections[1].content_raw != ""

    def test_section_2_content_has_prose(self, wt):
        assert "142 tests pass" in wt.sections[1].content_raw

    def test_section_2_content_has_bullet(self, wt):
        assert "No regressions" in wt.sections[1].content_raw

    def test_section_1_content_raw_empty_when_only_subsections(self, wt):
        # Section 1 starts directly with ### A — no direct content before it.
        assert wt.sections[0].content_raw == ""

    def test_no_intro_section_has_content_raw(self):
        wt2 = _parse_source(NO_INTRO_MD)
        sec = wt2.sections[0]
        assert "docker compose" in sec.content_raw


# ---------------------------------------------------------------------------
# TestEdgeCases
# ---------------------------------------------------------------------------

class TestEdgeCases:
    """Empty and minimal inputs are handled without raising."""

    def test_empty_source(self):
        wt = _parse_source("")
        assert wt.title == ""
        assert wt.intro == ""
        assert wt.sections == []

    def test_title_only(self):
        wt = _parse_source(TITLE_ONLY_MD)
        assert wt.title == "Minimal Run"
        assert wt.sections == []

    def test_section_with_no_content(self):
        md = "# Walkthrough - Empty\n\n## 1. Empty Section\n"
        wt = _parse_source(md)
        assert len(wt.sections) == 1
        assert wt.sections[0].content_raw == ""
        assert wt.sections[0].subsections == []

    def test_subsection_letter_is_uppercase(self):
        md = (
            "# Walkthrough - Case Test\n\n"
            "## 1. Section\n\n"
            "### a. lowercase letter subsection\n\nBody.\n"
        )
        wt = _parse_source(md)
        assert wt.sections[0].subsections[0].letter == "A"


# ---------------------------------------------------------------------------
# TestDataclassContract
# ---------------------------------------------------------------------------

class TestDataclassContract:
    """Walkthrough dataclasses can be round-tripped via asdict."""

    def test_asdict_is_json_serialisable(self):
        wt = _parse_source(FULL_WALKTHROUGH_MD)
        d = dataclasses.asdict(wt)
        serialised = json.dumps(d)
        assert "Phase 9 Hardening" in serialised

    def test_walkthrough_fields_present(self):
        wt = _parse_source(TITLE_ONLY_MD)
        assert hasattr(wt, "title")
        assert hasattr(wt, "intro")
        assert hasattr(wt, "sections")

    def test_section_fields_present(self):
        wt = _parse_source(NO_INTRO_MD)
        sec = wt.sections[0]
        assert hasattr(sec, "number")
        assert hasattr(sec, "title")
        assert hasattr(sec, "subsections")
        assert hasattr(sec, "content_raw")

    def test_subsection_fields_present(self):
        wt = _parse_source(FULL_WALKTHROUGH_MD)
        sub = wt.sections[0].subsections[0]
        assert hasattr(sub, "letter")
        assert hasattr(sub, "title")
        assert hasattr(sub, "content_raw")
