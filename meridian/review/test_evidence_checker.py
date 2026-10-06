"""
meridian/review/test_evidence_checker.py
------------------------------------------
Pytest unit tests for ``evidence_checker``.

All tests construct :class:`ImplementationPlan` and :class:`Walkthrough`
instances inline — no filesystem access.

Run with::

    pytest meridian/review/test_evidence_checker.py -v
"""

from __future__ import annotations

import dataclasses

import pytest

from meridian.parser.plan_parser import ChangeBlock, ImplementationPlan
from meridian.parser.walkthrough_parser import (
    Walkthrough,
    WalkthroughSection,
    WalkthroughSubsection,
)
from meridian.review.evidence_checker import (
    EvidenceItem,
    check_verification_evidence,
    collect_walkthrough_text,
    extract_verification_commands,
    find_unparseable_entries,
)


# ---------------------------------------------------------------------------
# Fixture helpers
# ---------------------------------------------------------------------------

def _make_plan(verification_plan: dict[str, list[str]]) -> ImplementationPlan:
    """Return a minimal ImplementationPlan with the given verification_plan."""
    return ImplementationPlan(
        title="Test Plan",
        user_review_required=[],
        open_questions=[],
        proposed_changes=[],
        verification_plan=verification_plan,
    )


def _make_walkthrough(
    title: str = "Test Walkthrough",
    intro: str = "",
    sections: list[WalkthroughSection] | None = None,
) -> Walkthrough:
    """Return a minimal Walkthrough."""
    return Walkthrough(title=title, intro=intro, sections=sections or [])


def _make_section(
    content_raw: str = "",
    subsections: list[WalkthroughSubsection] | None = None,
) -> WalkthroughSection:
    return WalkthroughSection(
        number="1",
        title="Section",
        content_raw=content_raw,
        subsections=subsections or [],
    )


def _make_subsection(content_raw: str = "") -> WalkthroughSubsection:
    return WalkthroughSubsection(letter="A", title="Subsection", content_raw=content_raw)


# ---------------------------------------------------------------------------
# TestExtractVerificationCommandsFromFenced
# ---------------------------------------------------------------------------


class TestExtractVerificationCommandsFromFenced:
    """Commands extracted from fenced code blocks in verification_plan."""

    def test_single_command_in_fence(self):
        plan = _make_plan(
            {"Automated Tests": ["```bash\npytest tests/ -v\n```"]}
        )
        cmds = extract_verification_commands(plan)
        assert cmds == ["pytest tests/ -v"]

    def test_multiple_commands_in_one_fence(self):
        plan = _make_plan(
            {
                "Automated Tests": [
                    "```bash\npytest tests/ -v\nblack --check app/\nruff check app/\n```"
                ]
            }
        )
        cmds = extract_verification_commands(plan)
        assert cmds == ["pytest tests/ -v", "black --check app/", "ruff check app/"]

    def test_comment_lines_in_fence_are_skipped(self):
        plan = _make_plan(
            {
                "Automated Tests": [
                    "```bash\n# Run tests\npytest tests/\n# End\n```"
                ]
            }
        )
        cmds = extract_verification_commands(plan)
        assert cmds == ["pytest tests/"]

    def test_blank_lines_in_fence_are_skipped(self):
        plan = _make_plan(
            {"Automated Tests": ["```bash\n\npytest tests/\n\n```"]}
        )
        cmds = extract_verification_commands(plan)
        assert cmds == ["pytest tests/"]

    def test_two_fenced_blocks_in_two_entries(self):
        plan = _make_plan(
            {
                "Automated Tests": [
                    "```bash\npytest tests/\n```",
                    "```bash\nmypy meridian/\n```",
                ]
            }
        )
        cmds = extract_verification_commands(plan)
        assert cmds == ["pytest tests/", "mypy meridian/"]

    def test_commands_across_multiple_subsections(self):
        plan = _make_plan(
            {
                "Automated Tests": ["```bash\npytest tests/ -v\n```"],
                "Manual Verification": ["```bash\nmypy app/\n```"],
            }
        )
        cmds = extract_verification_commands(plan)
        assert "pytest tests/ -v" in cmds
        assert "mypy app/" in cmds

    def test_no_language_tag_on_fence(self):
        """Fences without a language tag (```) still work."""
        plan = _make_plan({"Automated Tests": ["```\nruff check .\n```"]})
        cmds = extract_verification_commands(plan)
        assert cmds == ["ruff check ."]


# ---------------------------------------------------------------------------
# TestExtractVerificationCommandsFromInline
# ---------------------------------------------------------------------------


class TestExtractVerificationCommandsFromInline:
    """Commands extracted from inline code spans."""

    def test_single_inline_command(self):
        plan = _make_plan({"Automated Tests": ["`pytest tests/ -v`"]})
        cmds = extract_verification_commands(plan)
        assert cmds == ["pytest tests/ -v"]

    def test_inline_command_embedded_in_prose(self):
        plan = _make_plan(
            {"Automated Tests": ["Run `black --check src/` to verify formatting."]}
        )
        cmds = extract_verification_commands(plan)
        assert cmds == ["black --check src/"]

    def test_multiple_inline_codes_in_one_entry(self):
        """Multiple inline spans in one bullet → multiple candidates."""
        plan = _make_plan(
            {"Automated Tests": ["Run `black --check .` and `ruff check .`."]}
        )
        cmds = extract_verification_commands(plan)
        assert cmds == ["black --check .", "ruff check ."]

    def test_plain_prose_bullet_is_skipped(self):
        """Bullets with no backticks produce no commands."""
        plan = _make_plan(
            {"Manual Verification": ["No regressions introduced."]}
        )
        cmds = extract_verification_commands(plan)
        assert cmds == []

    def test_fenced_takes_precedence_over_inline(self):
        """
        When an entry contains both a fenced block and inline code, fenced
        extraction is used and inline codes are ignored for that entry.
        """
        entry = "Run `mypy .` or:\n```bash\npytest tests/\n```"
        plan = _make_plan({"Automated Tests": [entry]})
        cmds = extract_verification_commands(plan)
        assert "pytest tests/" in cmds
        # mypy should NOT appear — fenced block takes precedence
        assert "mypy ." not in cmds


# ---------------------------------------------------------------------------
# TestExtractVerificationCommandsDeduplication
# ---------------------------------------------------------------------------


class TestExtractVerificationCommandsDeduplication:
    """Duplicate command strings are removed, first appearance preserved."""

    def test_exact_duplicate_across_entries(self):
        plan = _make_plan(
            {
                "Automated Tests": [
                    "```bash\npytest tests/\n```",
                    "```bash\npytest tests/\n```",
                ]
            }
        )
        cmds = extract_verification_commands(plan)
        assert cmds.count("pytest tests/") == 1

    def test_exact_duplicate_across_subsections(self):
        plan = _make_plan(
            {
                "Automated Tests": ["```bash\nmypy .\n```"],
                "Manual Verification": ["```bash\nmypy .\n```"],
            }
        )
        cmds = extract_verification_commands(plan)
        assert cmds.count("mypy .") == 1

    def test_first_appearance_order_preserved(self):
        plan = _make_plan(
            {
                "Automated Tests": [
                    "```bash\npytest tests/\nblack --check .\n```",
                    "```bash\nruff check .\n```",
                ]
            }
        )
        cmds = extract_verification_commands(plan)
        assert cmds.index("pytest tests/") < cmds.index("black --check .")
        assert cmds.index("black --check .") < cmds.index("ruff check .")


# ---------------------------------------------------------------------------
# TestExtractVerificationCommandsEdgeCases
# ---------------------------------------------------------------------------


class TestExtractVerificationCommandsEdgeCases:
    """Edge cases: None plan, empty verification_plan."""

    def test_plan_is_none(self):
        assert extract_verification_commands(None) == []

    def test_empty_verification_plan(self):
        plan = _make_plan({})
        assert extract_verification_commands(plan) == []

    def test_subsection_with_empty_list(self):
        plan = _make_plan({"Automated Tests": []})
        assert extract_verification_commands(plan) == []

    def test_whitespace_only_lines_in_fence_skipped(self):
        plan = _make_plan({"Automated Tests": ["```bash\n   \npytest tests/\n   \n```"]})
        cmds = extract_verification_commands(plan)
        assert cmds == ["pytest tests/"]

    def test_commands_are_stripped(self):
        """Leading/trailing whitespace on a fence line is stripped."""
        plan = _make_plan({"Automated Tests": ["```bash\n  pytest tests/ -v  \n```"]})
        cmds = extract_verification_commands(plan)
        assert cmds == ["pytest tests/ -v"]


# ---------------------------------------------------------------------------
# TestCollectWalkthroughText
# ---------------------------------------------------------------------------


class TestCollectWalkthroughText:
    """collect_walkthrough_text assembles all raw text from a walkthrough."""

    def test_none_returns_empty_string(self):
        assert collect_walkthrough_text(None) == ""

    def test_title_included(self):
        wt = _make_walkthrough(title="My Walkthrough")
        assert "My Walkthrough" in collect_walkthrough_text(wt)

    def test_intro_included(self):
        wt = _make_walkthrough(intro="This is the intro paragraph.")
        assert "This is the intro paragraph." in collect_walkthrough_text(wt)

    def test_section_content_raw_included(self):
        section = _make_section(content_raw="pytest tests/ -v\n190 passed")
        wt = _make_walkthrough(sections=[section])
        text = collect_walkthrough_text(wt)
        assert "pytest tests/ -v" in text
        assert "190 passed" in text

    def test_subsection_content_raw_included(self):
        """Content in a subsection must also appear in the collected text."""
        sub = _make_subsection(content_raw="black --check app/\nAll checks passed.")
        section = _make_section(subsections=[sub])
        wt = _make_walkthrough(sections=[section])
        text = collect_walkthrough_text(wt)
        assert "black --check app/" in text
        assert "All checks passed." in text

    def test_subsection_content_raw_separate_from_section_content(self):
        """Both section content_raw and subsection content_raw are present."""
        sub = _make_subsection(content_raw="subsection content here")
        section = _make_section(
            content_raw="section direct content",
            subsections=[sub],
        )
        wt = _make_walkthrough(sections=[section])
        text = collect_walkthrough_text(wt)
        assert "section direct content" in text
        assert "subsection content here" in text

    def test_multiple_sections_all_included(self):
        s1 = _make_section(content_raw="content from section one")
        s2 = _make_section(content_raw="content from section two")
        wt = _make_walkthrough(sections=[s1, s2])
        text = collect_walkthrough_text(wt)
        assert "content from section one" in text
        assert "content from section two" in text

    def test_empty_walkthrough_fields_produce_no_noise(self):
        wt = _make_walkthrough(title="", intro="", sections=[])
        assert collect_walkthrough_text(wt) == ""


# ---------------------------------------------------------------------------
# TestCheckVerificationEvidence
# ---------------------------------------------------------------------------


class TestCheckVerificationEvidence:
    """check_verification_evidence wires extraction + substring matching."""

    def test_command_found_in_section_content_demonstrated_true(self):
        plan = _make_plan({"Automated Tests": ["```bash\npytest tests/ -v\n```"]})
        section = _make_section(content_raw="pytest tests/ -v\n190 passed, 0 failed")
        wt = _make_walkthrough(sections=[section])
        items = check_verification_evidence(plan, wt)
        assert len(items) == 1
        assert items[0].command == "pytest tests/ -v"
        assert items[0].demonstrated is True

    def test_command_not_found_demonstrated_false(self):
        plan = _make_plan({"Automated Tests": ["```bash\nblack --check app/\n```"]})
        wt = _make_walkthrough(intro="No mention of formatting tools.")
        items = check_verification_evidence(plan, wt)
        assert len(items) == 1
        assert items[0].command == "black --check app/"
        assert items[0].demonstrated is False

    def test_command_found_in_subsection_content_raw(self):
        """Evidence in a subsection's content_raw is detected."""
        plan = _make_plan({"Automated Tests": ["```bash\nmypy meridian/\n```"]})
        sub = _make_subsection(content_raw="mypy meridian/\nFound 0 errors in 5 files")
        section = _make_section(subsections=[sub])
        wt = _make_walkthrough(sections=[section])
        items = check_verification_evidence(plan, wt)
        assert items[0].demonstrated is True

    def test_command_found_only_in_intro(self):
        plan = _make_plan({"Automated Tests": ["`ruff check .`"]})
        wt = _make_walkthrough(intro="ruff check . — no issues found.")
        items = check_verification_evidence(plan, wt)
        assert items[0].demonstrated is True

    def test_multiple_commands_mixed_results(self):
        plan = _make_plan(
            {
                "Automated Tests": [
                    "```bash\npytest tests/ -v\nblack --check app/\n```"
                ]
            }
        )
        section = _make_section(content_raw="pytest tests/ -v\n31 passed, 0 failed")
        wt = _make_walkthrough(sections=[section])
        items = check_verification_evidence(plan, wt)
        assert len(items) == 2
        demonstrated = {i.command: i.demonstrated for i in items}
        assert demonstrated["pytest tests/ -v"] is True
        assert demonstrated["black --check app/"] is False

    def test_plan_none_returns_empty_list(self):
        wt = _make_walkthrough(intro="Some text.")
        assert check_verification_evidence(None, wt) == []

    def test_walkthrough_none_all_demonstrated_false(self):
        plan = _make_plan(
            {
                "Automated Tests": [
                    "```bash\npytest tests/\nmypy app/\n```"
                ]
            }
        )
        items = check_verification_evidence(plan, None)
        assert all(not item.demonstrated for item in items)

    def test_both_none_returns_empty_list(self):
        assert check_verification_evidence(None, None) == []

    def test_empty_verification_plan_returns_empty_list(self):
        plan = _make_plan({})
        wt = _make_walkthrough(intro="Lots of content.")
        assert check_verification_evidence(plan, wt) == []

    def test_match_is_exact_substring(self):
        """Partial matches do not count — only exact command string."""
        plan = _make_plan({"Automated Tests": ["```bash\npytest tests/ -v\n```"]})
        # Walkthrough mentions "pytest" but not the full "pytest tests/ -v"
        wt = _make_walkthrough(intro="The pytest framework was used here.")
        items = check_verification_evidence(plan, wt)
        assert items[0].demonstrated is False

    def test_returns_evidence_items_in_extraction_order(self):
        plan = _make_plan(
            {
                "Automated Tests": [
                    "```bash\npytest tests/\nblack --check .\nruff check .\n```"
                ]
            }
        )
        wt = _make_walkthrough()
        items = check_verification_evidence(plan, wt)
        assert [i.command for i in items] == [
            "pytest tests/",
            "black --check .",
            "ruff check .",
        ]

    def test_evidence_item_is_dataclass(self):
        plan = _make_plan({"Automated Tests": ["`pytest tests/`"]})
        wt = _make_walkthrough()
        items = check_verification_evidence(plan, wt)
        assert dataclasses.is_dataclass(items[0])
        assert hasattr(items[0], "command")
        assert hasattr(items[0], "demonstrated")


# ---------------------------------------------------------------------------
# TestWordBoundaryEvidenceCheck (BUG 1 Fix)
# ---------------------------------------------------------------------------


class TestWordBoundaryEvidenceCheck:
    """Word-boundary-aware evidence matching tests."""

    def test_prefix_substring_false_positive_is_false(self):
        """Plan specifies pytest tests/integration/, walkthrough ran pytest tests/integration/full_suite/ --verbose."""
        plan = _make_plan({"Automated Tests": ["`pytest tests/integration/`"]})
        section = _make_section(
            content_raw="Ran pytest tests/integration/full_suite/ --verbose --slow-only"
        )
        wt = _make_walkthrough(sections=[section])
        items = check_verification_evidence(plan, wt)
        assert len(items) == 1
        assert items[0].command == "pytest tests/integration/"
        assert items[0].demonstrated is False

    def test_standalone_match_with_punctuation_or_newline_is_true(self):
        """Standalone match followed by newline or period is demonstrated=True."""
        plan = _make_plan({"Automated Tests": ["`pytest tests/integration/`"]})
        section = _make_section(
            content_raw="Executed pytest tests/integration/.\nAll passed."
        )
        wt = _make_walkthrough(sections=[section])
        items = check_verification_evidence(plan, wt)
        assert items[0].demonstrated is True

    def test_multiple_occurrences_prefix_and_standalone_is_true(self):
        """If one occurrence is a prefix match and another is standalone, return True."""
        plan = _make_plan({"Automated Tests": ["`pytest tests/integration/`"]})
        section = _make_section(
            content_raw="First tried pytest tests/integration/full_suite/, then ran pytest tests/integration/."
        )
        wt = _make_walkthrough(sections=[section])
        items = check_verification_evidence(plan, wt)
        assert items[0].demonstrated is True


# ---------------------------------------------------------------------------
# TestFindUnparseableEntries (BUG 2 Fix)
# ---------------------------------------------------------------------------


class TestFindUnparseableEntries:
    """find_unparseable_entries identifies entries with 3+ backticks yielding 0 commands."""

    def test_nested_backticks_reproduction_entry_detected(self):
        """Entry with nested backticks producing 0 extracted commands is detected."""
        entry = "Run `echo `date`` to timestamp the build"
        plan = _make_plan({"Manual Verification": [entry]})
        unparseable = find_unparseable_entries(plan)
        assert unparseable == [entry]

    def test_valid_fenced_and_inline_entries_not_detected(self):
        """Valid fenced code blocks and inline code spans are not reported as unparseable."""
        fenced_entry = "```bash\npytest tests/ -v\n```"
        inline_entry = "Run `pytest tests/ -v` to verify."
        plan = _make_plan(
            {"Automated Tests": [fenced_entry, inline_entry]}
        )
        assert find_unparseable_entries(plan) == []

    def test_none_or_empty_plan_returns_empty_list(self):
        assert find_unparseable_entries(None) == []
        assert find_unparseable_entries(_make_plan({})) == []
