"""
meridian/discovery/test_brain_locator.py
------------------------------------------
Pytest unit tests for ``brain_locator``.

All tests use pytest's ``tmp_path`` fixture to build fake conversation
directories — the real ``~/.gemini/antigravity/brain`` directory is never
touched.

Run with::

    pytest meridian/discovery/test_brain_locator.py -v
"""

from __future__ import annotations

import time
from pathlib import Path

import pytest

from meridian.discovery.brain_locator import (
    ConversationArtifacts,
    get_latest_conversation,
    list_conversations,
    load_plan_for_conversation,
    get_conversation_by_id,
)


# ---------------------------------------------------------------------------
# Helpers
# ---------------------------------------------------------------------------

def _make_conv_dir(
    base: Path,
    name: str,
    *,
    with_plan: bool = False,
    with_task: bool = False,
    with_walkthrough: bool = False,
) -> Path:
    """
    Create a fake conversation subdirectory under *base*.

    Optionally populate it with ``implementation_plan.md``, ``task.md``,
    and/or ``walkthrough.md`` containing minimal valid content.
    """
    conv_dir = base / name
    conv_dir.mkdir(parents=True, exist_ok=True)

    if with_plan:
        (conv_dir / "implementation_plan.md").write_text(
            "# Implementation Plan - Test Plan\n\n## Open Questions\n\nNone. All constraints are clear.\n",
            encoding="utf-8",
        )
    if with_task:
        (conv_dir / "task.md").write_text(
            "- [ ] Example task\n",
            encoding="utf-8",
        )
    if with_walkthrough:
        (conv_dir / "walkthrough.md").write_text(
            "# Walkthrough - Test\n\nIntro text.\n\n## 1. Section\n\nBody.\n",
            encoding="utf-8",
        )
    return conv_dir


# ---------------------------------------------------------------------------
# Tests: list_conversations
# ---------------------------------------------------------------------------


class TestListConversations:
    """list_conversations scans and sorts conversation directories."""

    def test_returns_multiple_conversations_sorted_by_mtime_descending(
        self, tmp_path: Path
    ):
        """
        Three conversation dirs created with slight time gaps must come back
        newest-first regardless of lexicographic directory name order.
        """
        # Create dirs with a tiny sleep so their mtimes are strictly ordered.
        older = _make_conv_dir(tmp_path, "aaaa-oldest", with_plan=True, with_task=True)
        time.sleep(0.02)
        middle = _make_conv_dir(tmp_path, "bbbb-middle", with_plan=True)
        time.sleep(0.02)
        newest = _make_conv_dir(tmp_path, "cccc-newest", with_task=True)

        result = list_conversations(tmp_path)

        assert len(result) == 3
        # Most recently modified must be first.
        assert result[0].conversation_id == newest.name
        assert result[1].conversation_id == middle.name
        assert result[2].conversation_id == older.name

    def test_all_fields_populated_correctly(self, tmp_path: Path):
        """Files that exist are set; others are None."""
        _make_conv_dir(tmp_path, "conv-a", with_plan=True, with_task=True)

        result = list_conversations(tmp_path)

        assert len(result) == 1
        art = result[0]
        assert art.conversation_id == "conv-a"
        assert art.brain_dir == tmp_path / "conv-a"
        assert art.implementation_plan_path == tmp_path / "conv-a" / "implementation_plan.md"
        assert art.task_path == tmp_path / "conv-a" / "task.md"

    def test_missing_task_md_returns_task_path_none(self, tmp_path: Path):
        """A conversation dir with no task.md must set task_path to None."""
        _make_conv_dir(tmp_path, "no-task-conv", with_plan=True, with_task=False)

        result = list_conversations(tmp_path)

        assert len(result) == 1
        assert result[0].task_path is None
        # plan was created, so its path must be set
        assert result[0].implementation_plan_path is not None

    def test_missing_plan_md_returns_implementation_plan_path_none(
        self, tmp_path: Path
    ):
        """A conversation dir with no implementation_plan.md must set that field None."""
        _make_conv_dir(tmp_path, "no-plan-conv", with_plan=False, with_task=True)

        result = list_conversations(tmp_path)

        assert len(result) == 1
        assert result[0].implementation_plan_path is None
        assert result[0].task_path is not None

    def test_empty_base_dir_returns_empty_list(self, tmp_path: Path):
        """An existing but empty base_dir must yield an empty list."""
        result = list_conversations(tmp_path)
        assert result == []

    def test_nonexistent_base_dir_returns_empty_list(self, tmp_path: Path):
        """A base_dir that does not exist must return [] without raising."""
        ghost = tmp_path / "does-not-exist"
        assert not ghost.exists()

        result = list_conversations(ghost)

        assert result == []

    def test_files_in_base_dir_are_ignored(self, tmp_path: Path):
        """Loose files sitting directly inside base_dir are not returned."""
        (tmp_path / "stray_file.txt").write_text("ignore me", encoding="utf-8")
        _make_conv_dir(tmp_path, "real-conv", with_plan=True)

        result = list_conversations(tmp_path)

        assert len(result) == 1
        assert result[0].conversation_id == "real-conv"


# ---------------------------------------------------------------------------
# Tests: get_latest_conversation
# ---------------------------------------------------------------------------


class TestGetLatestConversation:
    """get_latest_conversation returns the newest entry or None."""

    def test_returns_most_recent_conversation(self, tmp_path: Path):
        _make_conv_dir(tmp_path, "old-conv")
        time.sleep(0.02)
        _make_conv_dir(tmp_path, "new-conv")

        result = get_latest_conversation(tmp_path)

        assert result is not None
        assert result.conversation_id == "new-conv"

    def test_returns_none_for_empty_base_dir(self, tmp_path: Path):
        result = get_latest_conversation(tmp_path)
        assert result is None

    def test_returns_none_for_nonexistent_base_dir(self, tmp_path: Path):
        ghost = tmp_path / "ghost"
        result = get_latest_conversation(ghost)
        assert result is None

    def test_returns_single_conversation_when_only_one_exists(
        self, tmp_path: Path
    ):
        _make_conv_dir(tmp_path, "solo-conv", with_plan=True)
        result = get_latest_conversation(tmp_path)
        assert result is not None
        assert result.conversation_id == "solo-conv"


# ---------------------------------------------------------------------------
# Tests: load_plan_for_conversation
# ---------------------------------------------------------------------------


class TestLoadPlanForConversation:
    """load_plan_for_conversation parses or returns None gracefully."""

    def test_returns_none_when_implementation_plan_path_is_none(
        self, tmp_path: Path
    ):
        """
        When no implementation_plan.md was found, load_plan_for_conversation
        must return None without raising.
        """
        artifacts = ConversationArtifacts(
            conversation_id="no-plan",
            brain_dir=tmp_path,
            implementation_plan_path=None,
            task_path=None,
            walkthrough_path=None,
        )

        result = load_plan_for_conversation(artifacts)

        assert result is None

    def test_parses_real_plan_file(self, tmp_path: Path):
        """
        When a valid implementation_plan.md exists, load_plan_for_conversation
        must return a populated ImplementationPlan with the correct title.
        """
        plan_file = tmp_path / "implementation_plan.md"
        plan_file.write_text(
            "# Implementation Plan - Brain Locator Test\n\n"
            "## Open Questions\n\nNone. All constraints are clear.\n",
            encoding="utf-8",
        )
        artifacts = ConversationArtifacts(
            conversation_id="with-plan",
            brain_dir=tmp_path,
            implementation_plan_path=plan_file,
            task_path=None,
            walkthrough_path=None,
        )

        result = load_plan_for_conversation(artifacts)

        assert result is not None
        assert result.title == "Brain Locator Test"

    def test_returns_none_when_task_path_is_none_but_plan_exists(
        self, tmp_path: Path
    ):
        """
        task_path being None should have no effect on plan loading.
        """
        plan_file = tmp_path / "implementation_plan.md"
        plan_file.write_text(
            "# Implementation Plan - Task None Test\n",
            encoding="utf-8",
        )
        artifacts = ConversationArtifacts(
            conversation_id="plan-no-task",
            brain_dir=tmp_path,
            implementation_plan_path=plan_file,
            task_path=None,
            walkthrough_path=None,
        )

        result = load_plan_for_conversation(artifacts)

        assert result is not None
        assert result.title == "Task None Test"


# ---------------------------------------------------------------------------
# Tests: ConversationArtifacts dataclass contract
# ---------------------------------------------------------------------------


class TestConversationArtifactsDataclass:
    """ConversationArtifacts is a plain dataclass with the required fields."""

    def test_required_fields_exist(self, tmp_path: Path):
        art = ConversationArtifacts(
            conversation_id="test-id",
            brain_dir=tmp_path,
            implementation_plan_path=None,
            task_path=None,
            walkthrough_path=None,
        )
        assert art.conversation_id == "test-id"
        assert art.brain_dir == tmp_path
        assert art.implementation_plan_path is None
        assert art.task_path is None
        assert art.walkthrough_path is None

    def test_dataclass_is_not_frozen(self, tmp_path: Path):
        """Fields must be mutable so callers can patch paths in tests."""
        art = ConversationArtifacts(
            conversation_id="mutable-test",
            brain_dir=tmp_path,
            implementation_plan_path=None,
            task_path=None,
            walkthrough_path=None,
        )
        new_path = tmp_path / "implementation_plan.md"
        art.implementation_plan_path = new_path  # must not raise
        assert art.implementation_plan_path == new_path


# ---------------------------------------------------------------------------
# Tests: walkthrough_path detection
# ---------------------------------------------------------------------------


class TestWalkthroughPathDetection:
    """walkthrough_path is set when walkthrough.md exists, None otherwise."""

    def test_walkthrough_path_set_when_file_present(self, tmp_path: Path):
        _make_conv_dir(tmp_path, "full-conv",
                       with_plan=True, with_task=True, with_walkthrough=True)

        result = list_conversations(tmp_path)

        assert len(result) == 1
        art = result[0]
        assert art.walkthrough_path == tmp_path / "full-conv" / "walkthrough.md"

    def test_walkthrough_path_none_when_file_absent(self, tmp_path: Path):
        _make_conv_dir(tmp_path, "no-walkthrough", with_plan=True, with_task=True)

        result = list_conversations(tmp_path)

        assert len(result) == 1
        assert result[0].walkthrough_path is None

    def test_walkthrough_path_independent_of_other_fields(self, tmp_path: Path):
        """walkthrough_path=None even when plan and task are absent too."""
        _make_conv_dir(tmp_path, "empty-conv")

        result = list_conversations(tmp_path)

        assert len(result) == 1
        art = result[0]
        assert art.walkthrough_path is None
        assert art.implementation_plan_path is None
        assert art.task_path is None


# ---------------------------------------------------------------------------
# Tests: get_conversation_by_id
# ---------------------------------------------------------------------------


class TestGetConversationById:
    """get_conversation_by_id finds the correct conversation or returns None."""

    def test_found_by_id(self, tmp_path: Path):
        _make_conv_dir(tmp_path, "conv-a")
        _make_conv_dir(tmp_path, "conv-b")

        result = get_conversation_by_id("conv-a", tmp_path)
        assert result is not None
        assert result.conversation_id == "conv-a"

        result = get_conversation_by_id("conv-b", tmp_path)
        assert result is not None
        assert result.conversation_id == "conv-b"

    def test_not_found_returns_none(self, tmp_path: Path):
        _make_conv_dir(tmp_path, "conv-a")

        result = get_conversation_by_id("conv-ghost", tmp_path)
        assert result is None

