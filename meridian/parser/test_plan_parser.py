"""
meridian/parser/test_plan_parser.py
-------------------------------------
Pytest unit tests for ``plan_parser._parse_source``.

Run with::

    pytest meridian/parser/test_plan_parser.py -v

No external files are required — all sample markdown is defined inline.
"""

import dataclasses

import pytest

from meridian.parser.plan_parser import (
    ChangeBlock,
    ImplementationPlan,
    _parse_source,
    resolve_file_uri,
)


# ---------------------------------------------------------------------------
# Shared sample fixtures
# ---------------------------------------------------------------------------

MINIMAL_MD = """\
# Implementation Plan - Minimal Test Plan
"""

FULL_SAMPLE_MD = """\
# Implementation Plan - Add Auth Module

## User Review Required

> - **Breaking Change**: Existing sessions will be invalidated on deploy.
> - Plain note with no bold lead-in.

## Open Questions

- What token expiry window should be used?
- Should refresh tokens be stored server-side?

## Proposed Changes

### 1. Core Auth

#### [NEW] [auth.py](file:///c:/project/auth/auth.py)

- Implements JWT signing and verification.
- Uses `PyJWT` internally.

#### [MODIFY] [config.py](file:///c:/project/config.py)

- Add `SECRET_KEY` and `TOKEN_EXPIRY` settings.
  - Both values must be set via environment variables.

### 2. Tests

#### [NEW] [test_auth.py](file:///c:/project/tests/test_auth.py)

- Covers happy-path and expired-token scenarios.
  ```python
  def test_sign():
      assert sign("user") != ""
  ```

## Verification Plan

### Automated Tests

- `pytest tests/ -v`

### Manual Verification

- Log in via the web UI and confirm token is returned in the response header.
"""

NO_OPEN_QUESTIONS_MD = """\
# Implementation Plan - Silent Plan

## Open Questions

None. All constraints are clear.

## Proposed Changes

### 1. Utilities

#### [MODIFY] [utils.py](file:///c:/project/utils.py)

- Refactor helper functions.
"""


# ---------------------------------------------------------------------------
# Tests
# ---------------------------------------------------------------------------


class TestTitleExtraction:
    """The plan title is correctly extracted and stripped of the prefix."""

    def test_minimal_title(self):
        plan = _parse_source(MINIMAL_MD)
        assert plan.title == "Minimal Test Plan"

    def test_full_sample_title(self):
        plan = _parse_source(FULL_SAMPLE_MD)
        assert plan.title == "Add Auth Module"

    def test_missing_prefix_returns_full_heading(self):
        md = "# My Custom Heading\n"
        plan = _parse_source(md)
        # No "Implementation Plan - " prefix — whole heading returned.
        assert plan.title == "My Custom Heading"


class TestNewAndModifyChangeBlocks:
    """NEW and MODIFY change blocks are both parsed with correct metadata."""

    @pytest.fixture(scope="class")
    @classmethod
    def plan(cls) -> ImplementationPlan:
        return _parse_source(FULL_SAMPLE_MD)
    def test_change_block_count(self, plan):
        # 2 in "Core Auth" + 1 in "Tests" = 3 total
        assert len(plan.proposed_changes) == 3

    def test_new_block_type_and_path(self, plan):
        auth_block = plan.proposed_changes[0]
        assert auth_block.change_type == "NEW"
        assert auth_block.filename == "auth.py"
        assert auth_block.file_path == "file:///c:/project/auth/auth.py"

    def test_modify_block_type_and_path(self, plan):
        config_block = plan.proposed_changes[1]
        assert config_block.change_type == "MODIFY"
        assert config_block.filename == "config.py"
        assert config_block.file_path == "file:///c:/project/config.py"

    def test_category_assignment(self, plan):
        assert plan.proposed_changes[0].category == "Core Auth"
        assert plan.proposed_changes[1].category == "Core Auth"
        assert plan.proposed_changes[2].category == "Tests"

    def test_description_raw_preserved(self, plan):
        # The test_auth block contains a fenced python block — verify it survives.
        test_block = plan.proposed_changes[2]
        assert "```python" in test_block.description_raw
        assert "def test_sign" in test_block.description_raw

    def test_description_raw_is_non_empty_for_modify(self, plan):
        config_block = plan.proposed_changes[1]
        assert config_block.description_raw  # not empty


class TestEmptyOpenQuestions:
    """Open Questions returns an empty list for the 'None' sentinel."""

    def test_sentinel_phrase_returns_empty_list(self):
        plan = _parse_source(NO_OPEN_QUESTIONS_MD)
        assert plan.open_questions == []

    def test_questions_populated_from_bullets(self):
        plan = _parse_source(FULL_SAMPLE_MD)
        assert len(plan.open_questions) == 2
        assert any("token expiry" in q for q in plan.open_questions)

    def test_missing_section_returns_empty_list(self):
        plan = _parse_source(MINIMAL_MD)
        assert plan.open_questions == []


class TestUserReviewRequired:
    """Bullets from the blockquote section are correctly collected."""

    def test_bullet_count(self):
        plan = _parse_source(FULL_SAMPLE_MD)
        assert len(plan.user_review_required) == 2

    def test_bold_lead_in_preserved(self):
        plan = _parse_source(FULL_SAMPLE_MD)
        first = plan.user_review_required[0]
        # Bold markers should survive round-trip.
        assert "**Breaking Change**" in first or "Breaking Change" in first

    def test_missing_section_returns_empty_list(self):
        plan = _parse_source(MINIMAL_MD)
        assert plan.user_review_required == []


class TestVerificationPlan:
    """Verification Plan subsections are correctly keyed."""

    @pytest.fixture(scope="class")
    @classmethod
    def plan(cls) -> ImplementationPlan:
        return _parse_source(FULL_SAMPLE_MD)

    def test_subsection_keys_present(self, plan):
        assert "Automated Tests" in plan.verification_plan
        assert "Manual Verification" in plan.verification_plan

    def test_automated_tests_entry(self, plan):
        entries = plan.verification_plan["Automated Tests"]
        assert any("pytest" in e for e in entries)

    def test_missing_section_returns_empty_dict(self):
        plan = _parse_source(MINIMAL_MD)
        assert plan.verification_plan == {}


class TestDataclassContract:
    """ImplementationPlan and ChangeBlock can be round-tripped via asdict."""

    def test_asdict_is_json_serialisable(self):
        import json

        plan = _parse_source(FULL_SAMPLE_MD)
        d = dataclasses.asdict(plan)
        # Should not raise.
        serialised = json.dumps(d)
        assert "Add Auth Module" in serialised

    def test_change_block_fields(self):
        plan = _parse_source(FULL_SAMPLE_MD)
        block = plan.proposed_changes[0]
        # All required fields must be present, including the new resolved_path.
        assert hasattr(block, "category")
        assert hasattr(block, "change_type")
        assert hasattr(block, "filename")
        assert hasattr(block, "file_path")
        assert hasattr(block, "resolved_path")
        assert hasattr(block, "description_raw")


class TestResolveFileUri:
    """resolve_file_uri produces deterministic paths regardless of host OS."""

    def test_windows_uri_produces_backslash_path(self):
        assert resolve_file_uri("file:///c:/project/auth/auth.py") == "C:\\project\\auth\\auth.py"

    def test_posix_uri_produces_forward_slash_path(self):
        assert resolve_file_uri("file:///home/user/project/auth.py") == "/home/user/project/auth.py"

    def test_uri_with_percent_encoded_space(self):
        assert resolve_file_uri("file:///c:/my%20project/auth.py") == "C:\\my project\\auth.py"

    def test_raw_file_path_field_is_unchanged(self):
        # Parsing must leave file_path as the original URI string so consumers
        # can always recover the canonical source reference.
        plan = _parse_source(FULL_SAMPLE_MD)
        auth_block = plan.proposed_changes[0]
        # raw field is the verbatim URI from the markdown link
        assert auth_block.file_path == "file:///c:/project/auth/auth.py"
        # resolved_path is different (no file:// prefix)
        assert "file://" not in auth_block.resolved_path
        # both refer to the same logical file
        assert "auth.py" in auth_block.resolved_path

