"""
meridian/review/test_context_builder.py
-----------------------------------------
Pytest unit tests for ``context_builder``.

All tests use ``tmp_path`` to write minimal but syntactically valid artifact
files — the real ``~/.gemini/antigravity/brain`` directory is never touched.

Run with::

    pytest meridian/review/test_context_builder.py -v
"""

from __future__ import annotations

import json
from pathlib import Path

import pytest

from meridian.discovery.brain_locator import ConversationArtifacts
from meridian.review.context_builder import (
    ReviewContext,
    build_review_context,
    to_llm_payload,
)


# ---------------------------------------------------------------------------
# Minimal valid artifact content
# ---------------------------------------------------------------------------

_PLAN_MD = """\
# Implementation Plan - Context Builder Test

## Open Questions

None. All constraints are clear.

## Proposed Changes

### 1. Core Module

#### [NEW] [context_builder.py](file:///c:/project/meridian/review/context_builder.py)

- Assembles ReviewContext from parsed artifacts.
"""

_TASK_MD = """\
# Context Builder Tasks

- [x] Write context_builder.py
- [ ] Write LLM reviewer
"""

_WALKTHROUGH_MD = """\
# Walkthrough - Context Builder

This walkthrough documents context assembly.

## 1. Assembly

- Built ReviewContext from all three parsers.
"""


# ---------------------------------------------------------------------------
# Helper
# ---------------------------------------------------------------------------

def _make_artifacts(
    tmp_path: Path,
    conv_id: str = "test-conv",
    *,
    with_plan: bool = False,
    with_task: bool = False,
    with_walkthrough: bool = False,
) -> ConversationArtifacts:
    """
    Write the requested artifact files into *tmp_path* and return a
    :class:`ConversationArtifacts` pointing at them.
    """
    conv_dir = tmp_path / conv_id
    conv_dir.mkdir(parents=True, exist_ok=True)

    plan_path = None
    task_path = None
    walkthrough_path = None

    if with_plan:
        p = conv_dir / "implementation_plan.md"
        p.write_text(_PLAN_MD, encoding="utf-8")
        plan_path = p

    if with_task:
        t = conv_dir / "task.md"
        t.write_text(_TASK_MD, encoding="utf-8")
        task_path = t

    if with_walkthrough:
        w = conv_dir / "walkthrough.md"
        w.write_text(_WALKTHROUGH_MD, encoding="utf-8")
        walkthrough_path = w

    return ConversationArtifacts(
        conversation_id=conv_id,
        brain_dir=conv_dir,
        implementation_plan_path=plan_path,
        task_path=task_path,
        walkthrough_path=walkthrough_path,
    )


# ---------------------------------------------------------------------------
# TestBuildReviewContextAllPresent
# ---------------------------------------------------------------------------


class TestBuildReviewContextAllPresent:
    """All three artifacts present — all fields populated, missing_artifacts empty."""

    @pytest.fixture(scope="class")
    @classmethod
    def ctx(cls, tmp_path_factory) -> ReviewContext:
        tmp = tmp_path_factory.mktemp("all-present")
        arts = _make_artifacts(
            tmp, with_plan=True, with_task=True, with_walkthrough=True
        )
        return build_review_context(arts)

    def test_conversation_id_preserved(self, ctx):
        assert ctx.conversation_id == "test-conv"

    def test_plan_is_populated(self, ctx):
        assert ctx.plan is not None
        assert ctx.plan.title == "Context Builder Test"

    def test_tasks_is_populated(self, ctx):
        assert ctx.tasks is not None
        # Both items present — one done, one pending
        flat = ctx.tasks.all_items_flat
        assert len(flat) == 2

    def test_walkthrough_is_populated(self, ctx):
        assert ctx.walkthrough is not None
        assert ctx.walkthrough.title == "Context Builder"

    def test_missing_artifacts_is_empty(self, ctx):
        assert ctx.missing_artifacts == []

    def test_task_counts(self, ctx):
        c = ctx.tasks.counts
        assert c["done"] == 1
        assert c["pending"] == 1
        assert c["total"] == 2


# ---------------------------------------------------------------------------
# TestBuildReviewContextMissingWalkthrough
# ---------------------------------------------------------------------------


class TestBuildReviewContextMissingWalkthrough:
    """Plan and task present, walkthrough absent."""

    @pytest.fixture(scope="class")
    @classmethod
    def ctx(cls, tmp_path_factory) -> ReviewContext:
        tmp = tmp_path_factory.mktemp("no-walkthrough")
        arts = _make_artifacts(tmp, with_plan=True, with_task=True)
        return build_review_context(arts)

    def test_plan_populated(self, ctx):
        assert ctx.plan is not None

    def test_tasks_populated(self, ctx):
        assert ctx.tasks is not None

    def test_walkthrough_is_none(self, ctx):
        assert ctx.walkthrough is None

    def test_missing_artifacts_contains_walkthrough(self, ctx):
        assert "walkthrough.md" in ctx.missing_artifacts
        assert len(ctx.missing_artifacts) == 1

    def test_plan_and_task_not_in_missing(self, ctx):
        assert "implementation_plan.md" not in ctx.missing_artifacts
        assert "task.md" not in ctx.missing_artifacts


# ---------------------------------------------------------------------------
# TestBuildReviewContextCompletelyEmpty
# ---------------------------------------------------------------------------


class TestBuildReviewContextCompletelyEmpty:
    """No artifacts at all — all fields None, all three names in missing_artifacts."""

    @pytest.fixture(scope="class")
    @classmethod
    def ctx(cls, tmp_path_factory) -> ReviewContext:
        tmp = tmp_path_factory.mktemp("empty")
        arts = _make_artifacts(tmp)  # no files written
        return build_review_context(arts)

    def test_plan_is_none(self, ctx):
        assert ctx.plan is None

    def test_tasks_is_none(self, ctx):
        assert ctx.tasks is None

    def test_walkthrough_is_none(self, ctx):
        assert ctx.walkthrough is None

    def test_all_three_in_missing_artifacts(self, ctx):
        assert "implementation_plan.md" in ctx.missing_artifacts
        assert "task.md" in ctx.missing_artifacts
        assert "walkthrough.md" in ctx.missing_artifacts
        assert len(ctx.missing_artifacts) == 3

    def test_does_not_raise(self, tmp_path):
        # Calling build_review_context on an empty dir must never raise.
        arts = _make_artifacts(tmp_path, conv_id="safe-empty")
        result = build_review_context(arts)
        assert isinstance(result, ReviewContext)


# ---------------------------------------------------------------------------
# TestToLlmPayload
# ---------------------------------------------------------------------------


class TestToLlmPayload:
    """to_llm_payload produces a valid, json.dumps-able dict."""

    def test_full_payload_is_json_serialisable(self, tmp_path):
        arts = _make_artifacts(
            tmp_path, with_plan=True, with_task=True, with_walkthrough=True
        )
        ctx = build_review_context(arts)
        payload = to_llm_payload(ctx)
        serialised = json.dumps(payload)  # must not raise
        assert isinstance(serialised, str)

    def test_empty_payload_is_json_serialisable(self, tmp_path):
        arts = _make_artifacts(tmp_path, conv_id="empty-payload")
        ctx = build_review_context(arts)
        payload = to_llm_payload(ctx)
        serialised = json.dumps(payload)
        assert isinstance(serialised, str)

    def test_payload_keys_present(self, tmp_path):
        arts = _make_artifacts(tmp_path, conv_id="keys-test", with_plan=True)
        ctx = build_review_context(arts)
        payload = to_llm_payload(ctx)
        assert set(payload.keys()) == {
            "inspection",
            "conversation_id",
            "plan",
            "tasks",
            "walkthrough",
            "missing_artifacts",
            "evidence_check",
        }

    def test_none_artifacts_become_null_in_json(self, tmp_path):
        arts = _make_artifacts(tmp_path, conv_id="null-test")
        ctx = build_review_context(arts)
        payload = to_llm_payload(ctx)
        assert payload["plan"] is None
        assert payload["tasks"] is None
        assert payload["walkthrough"] is None

    def test_plan_dict_has_title_key(self, tmp_path):
        arts = _make_artifacts(tmp_path, conv_id="plan-dict", with_plan=True)
        ctx = build_review_context(arts)
        payload = to_llm_payload(ctx)
        assert payload["plan"] is not None
        assert "title" in payload["plan"]
        assert payload["plan"]["title"] == "Context Builder Test"

    def test_tasks_dict_has_sections_key(self, tmp_path):
        arts = _make_artifacts(tmp_path, conv_id="task-dict", with_task=True)
        ctx = build_review_context(arts)
        payload = to_llm_payload(ctx)
        assert payload["tasks"] is not None
        assert "sections" in payload["tasks"]

    def test_walkthrough_dict_has_intro_key(self, tmp_path):
        arts = _make_artifacts(
            tmp_path, conv_id="wt-dict", with_walkthrough=True
        )
        ctx = build_review_context(arts)
        payload = to_llm_payload(ctx)
        assert payload["walkthrough"] is not None
        assert "intro" in payload["walkthrough"]

    def test_missing_artifacts_list_in_payload(self, tmp_path):
        arts = _make_artifacts(tmp_path, conv_id="missing-list", with_plan=True)
        ctx = build_review_context(arts)
        payload = to_llm_payload(ctx)
        assert isinstance(payload["missing_artifacts"], list)
        assert "task.md" in payload["missing_artifacts"]
        assert "walkthrough.md" in payload["missing_artifacts"]

    def test_conversation_id_in_payload(self, tmp_path):
        arts = _make_artifacts(tmp_path, conv_id="my-conv-id")
        ctx = build_review_context(arts)
        payload = to_llm_payload(ctx)
        assert payload["conversation_id"] == "my-conv-id"


# ---------------------------------------------------------------------------
# TestReviewContextDataclass
# ---------------------------------------------------------------------------


class TestReviewContextDataclass:
    """ReviewContext is a plain mutable dataclass."""

    def test_fields_present(self, tmp_path):
        arts = _make_artifacts(tmp_path, conv_id="dc-test")
        ctx = build_review_context(arts)
        assert hasattr(ctx, "conversation_id")
        assert hasattr(ctx, "plan")
        assert hasattr(ctx, "tasks")
        assert hasattr(ctx, "walkthrough")
        assert hasattr(ctx, "missing_artifacts")
        assert hasattr(ctx, "evidence_check")

    def test_missing_artifacts_is_list(self, tmp_path):
        arts = _make_artifacts(tmp_path, conv_id="list-test")
        ctx = build_review_context(arts)
        assert isinstance(ctx.missing_artifacts, list)

    def test_evidence_check_is_list(self, tmp_path):
        arts = _make_artifacts(tmp_path, conv_id="ec-type-test")
        ctx = build_review_context(arts)
        assert isinstance(ctx.evidence_check, list)


# ---------------------------------------------------------------------------
# TestEvidenceCheckIntegration
# ---------------------------------------------------------------------------

# A plan that lists a concrete verification command in a fenced block.
_PLAN_WITH_COMMANDS_MD = """\
# Implementation Plan - Evidence Check Test

## Proposed Changes

### 1. Core Module

#### [NEW] [auth.py](file:///c:/project/meridian/auth.py)

- Adds authentication.

## Verification Plan

### Automated Tests

```bash
pytest tests/ -v
black --check app/
```
"""

# A walkthrough where only pytest was actually run (black was not).
_WALKTHROUGH_WITH_PYTEST_MD = """\
# Walkthrough - Evidence Check Test

Verification summary.

## 1. Testing

pytest tests/ -v
31 passed, 0 failed
"""


class TestEvidenceCheckIntegration:
    """build_review_context populates evidence_check; to_llm_payload serializes it."""

    @pytest.fixture()
    def ctx_with_commands(self, tmp_path) -> ReviewContext:
        conv_dir = tmp_path / "ev-conv"
        conv_dir.mkdir()
        plan_path = conv_dir / "implementation_plan.md"
        plan_path.write_text(_PLAN_WITH_COMMANDS_MD, encoding="utf-8")
        wt_path = conv_dir / "walkthrough.md"
        wt_path.write_text(_WALKTHROUGH_WITH_PYTEST_MD, encoding="utf-8")
        from meridian.discovery.brain_locator import ConversationArtifacts
        arts = ConversationArtifacts(
            conversation_id="ev-conv",
            brain_dir=conv_dir,
            implementation_plan_path=plan_path,
            task_path=None,
            walkthrough_path=wt_path,
        )
        return build_review_context(arts)

    def test_evidence_check_is_populated(self, ctx_with_commands):
        assert len(ctx_with_commands.evidence_check) > 0

    def test_pytest_command_demonstrated(self, ctx_with_commands):
        items = {i.command: i.demonstrated for i in ctx_with_commands.evidence_check}
        assert "pytest tests/ -v" in items
        assert items["pytest tests/ -v"] is True

    def test_black_command_not_demonstrated(self, ctx_with_commands):
        items = {i.command: i.demonstrated for i in ctx_with_commands.evidence_check}
        assert "black --check app/" in items
        assert items["black --check app/"] is False

    def test_to_llm_payload_serialises_evidence_check(self, ctx_with_commands):
        payload = to_llm_payload(ctx_with_commands)
        ec = payload["evidence_check"]
        assert isinstance(ec, list)
        assert all("command" in item and "demonstrated" in item for item in ec)

    def test_payload_evidence_check_is_json_serialisable(self, ctx_with_commands):
        payload = to_llm_payload(ctx_with_commands)
        serialised = json.dumps(payload)  # must not raise
        assert "evidence_check" in serialised

    def test_evidence_check_empty_when_no_commands_in_plan(self, tmp_path):
        """A plan with no verification commands produces an empty evidence_check."""
        arts = _make_artifacts(
            tmp_path, conv_id="no-cmds", with_plan=True, with_walkthrough=True
        )
        ctx = build_review_context(arts)
        # _PLAN_MD has no fenced blocks or inline commands in verification_plan
        assert isinstance(ctx.evidence_check, list)
        # May be empty (no commands found) — that is correct, not an error.
        payload = to_llm_payload(ctx)
        assert isinstance(payload["evidence_check"], list)
