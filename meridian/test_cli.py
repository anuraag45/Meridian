"""
meridian/test_cli.py
---------------------
Pytest unit tests for ``meridian.cli``.

All tests mock both ``brain_locator`` functions and ``llm_reviewer.review`` so
no filesystem checks or network calls are made.

Run with::

    pytest meridian/test_cli.py -v
"""

from __future__ import annotations

import sys
from pathlib import Path
from unittest.mock import MagicMock, patch

import pytest

from meridian.cli import _artifact_indicator, main
from meridian.discovery.brain_locator import ConversationArtifacts
from meridian.persistence.store import ReviewRecord
from meridian.review.llm_reviewer import ScoredIssue, Verdict

# ---------------------------------------------------------------------------
# Shared helpers
# ---------------------------------------------------------------------------


def _make_conv(
    conv_id: str,
    *,
    has_plan: bool = True,
    has_task: bool = True,
    has_walkthrough: bool = True,
) -> ConversationArtifacts:
    """Build a fake ConversationArtifacts without touching the filesystem."""
    return ConversationArtifacts(
        conversation_id=conv_id,
        brain_dir=Path(f"/fake/{conv_id}"),
        implementation_plan_path=Path(f"/fake/{conv_id}/implementation_plan.md")
        if has_plan
        else None,
        task_path=Path(f"/fake/{conv_id}/task.md") if has_task else None,
        walkthrough_path=Path(f"/fake/{conv_id}/walkthrough.md") if has_walkthrough else None,
    )


def _make_ctx(conv_id: str, missing: list[str] | None = None) -> MagicMock:
    ctx = MagicMock()
    ctx.conversation_id = conv_id
    ctx.missing_artifacts = missing or []
    return ctx


@pytest.fixture(autouse=True)
def mock_is_interactive_true():
    """Mock _is_interactive to return True by default to maintain interactive test compatibility."""
    with patch("meridian.cli._is_interactive", return_value=True) as m:
        yield m


# ---------------------------------------------------------------------------
# TestCliReview — "review" subcommand (all existing tests, patch targets
# updated to match the refactored module-level names)
# ---------------------------------------------------------------------------


class TestCliReview:
    """Tests for the 'review' CLI command."""

    @pytest.fixture
    def mock_locator(self):
        """Mock out the conversation discovery helpers."""
        with (
            patch("meridian.cli.get_latest_conversation") as mock_latest,
            patch("meridian.cli.get_conversation_by_id") as mock_by_id,
        ):
            yield mock_latest, mock_by_id

    @pytest.fixture
    def mock_context(self):
        """Mock out ReviewContext builder and serialization."""
        with (
            patch("meridian.cli.build_review_context") as mock_build,
            patch("meridian.cli.to_llm_payload") as mock_payload,
        ):
            yield mock_build, mock_payload

    @pytest.fixture
    def mock_review(self):
        """Mock out the LLM reviewer."""
        with patch("meridian.cli.run_review") as mock_run:
            yield mock_run

    @pytest.fixture(autouse=True)
    def mock_interactive_session(self):
        """Mock out the interactive session loop to prevent blocking."""
        with patch("meridian.cli._interactive_session") as m:
            m.return_value = 0
            yield m

    def test_approved_verdict_exits_0(self, mock_locator, mock_context, mock_review, capsys):
        """Approved status must print report and exit 0."""
        mock_latest, _ = mock_locator
        mock_build, mock_payload = mock_context

        conv = _make_conv("conv-123")
        mock_latest.return_value = conv

        ctx_mock = _make_ctx("conv-123")
        mock_build.return_value = ctx_mock
        mock_payload.return_value = {"fake": "payload"}

        mock_review.return_value = Verdict(
            status="approved",
            summary="All tests pass cleanly.",
            issues=[],
            overall_severity="none",
        )

        exit_code = main(["review"])

        assert exit_code == 0
        captured = capsys.readouterr()
        assert "Verdict: ✅ APPROVED (Overall Severity: ⚪ NONE)" in captured.out
        assert "All tests pass cleanly." in captured.out
        assert "No issues identified." in captured.out
        assert "conv-123" in captured.out
        mock_review.assert_called_once_with({"fake": "payload"})

    def test_changes_requested_verdict_exits_1(
        self, mock_locator, mock_context, mock_review, mock_interactive_session, capsys
    ):
        """Changes requested status must print report and exit 1."""
        mock_interactive_session.return_value = 1
        mock_latest, _ = mock_locator
        mock_build, mock_payload = mock_context

        conv = _make_conv("conv-456", has_walkthrough=False)
        mock_latest.return_value = conv

        ctx_mock = _make_ctx("conv-456", missing=["walkthrough.md"])
        mock_build.return_value = ctx_mock

        mock_review.return_value = Verdict(
            status="changes_requested",
            summary="Implementation missing walkthrough confirmation.",
            issues=[ScoredIssue("walkthrough.md is missing", "moderate")],
            overall_severity="moderate",
        )

        exit_code = main(["review"])

        assert exit_code == 1
        captured = capsys.readouterr()
        assert "Verdict: ⚠️  CHANGES REQUESTED (Overall Severity: 🟡 MODERATE)" in captured.out
        assert "[🟡 MODERATE] walkthrough.md is missing" in captured.out
        assert "walkthrough.md: MISSING" in captured.out

    def test_rejected_verdict_exits_1(
        self, mock_locator, mock_context, mock_review, mock_interactive_session, capsys
    ):
        """Rejected status must print report and exit 1."""
        mock_interactive_session.return_value = 1
        mock_latest, _ = mock_locator
        mock_build, _ = mock_context

        conv = _make_conv("conv-789")
        mock_latest.return_value = conv

        ctx_mock = _make_ctx("conv-789")
        mock_build.return_value = ctx_mock

        mock_review.return_value = Verdict(
            status="rejected",
            summary="Violates security constraints.",
            issues=[ScoredIssue("Hardcoded credentials found in config.py", "critical")],
            overall_severity="critical",
        )

        exit_code = main(["review"])

        assert exit_code == 1
        captured = capsys.readouterr()
        assert "Verdict: ❌ REJECTED (Overall Severity: 🔴 CRITICAL)" in captured.out
        assert "Hardcoded credentials" in captured.out

    def test_no_conversation_found_exits_1(self, mock_locator, capsys):
        """If no conversation is found, print error to stderr and exit 1."""
        mock_latest, _ = mock_locator
        mock_latest.return_value = None

        exit_code = main(["review"])

        assert exit_code == 1
        captured = capsys.readouterr()
        assert "Error: No conversations found" in captured.err

    def test_all_three_artifacts_missing_exits_1(
        self, mock_locator, mock_context, mock_review, mock_interactive_session, capsys
    ):
        """If all artifacts are missing, exit 1 without calling review()."""
        mock_interactive_session.return_value = 1
        mock_latest, _ = mock_locator
        mock_build, _ = mock_context

        conv = _make_conv("conv-empty", has_plan=False, has_task=False, has_walkthrough=False)
        mock_latest.return_value = conv

        ctx_mock = _make_ctx(
            "conv-empty", missing=["implementation_plan.md", "task.md", "walkthrough.md"]
        )
        mock_build.return_value = ctx_mock

        exit_code = main(["review"])

        assert exit_code == 1
        captured = capsys.readouterr()
        assert "Error: Nothing to review" in captured.err
        mock_review.assert_not_called()

    def test_runtime_error_from_review_exits_2(
        self, mock_locator, mock_context, mock_review, capsys
    ):
        """RuntimeError from review (e.g. missing API key) must exit 2 with error printed."""
        mock_latest, _ = mock_locator
        mock_build, _ = mock_context

        conv = _make_conv("conv-err", has_task=False, has_walkthrough=False)
        mock_latest.return_value = conv

        ctx_mock = _make_ctx("conv-err", missing=["task.md", "walkthrough.md"])
        mock_build.return_value = ctx_mock

        mock_review.side_effect = RuntimeError("OPENAI_API_KEY environment variable is not set.")

        exit_code = main(["review"])

        assert exit_code == 2
        captured = capsys.readouterr()
        assert "Error: OPENAI_API_KEY" in captured.err

    def test_conversation_id_passed_correctly(self, mock_locator, mock_context, mock_review):
        """The CLI must pass the conversation-id and base-dir to get_conversation_by_id."""
        _, mock_by_id = mock_locator
        mock_build, _ = mock_context

        conv = _make_conv("conv-specific", has_task=False, has_walkthrough=False)
        mock_by_id.return_value = conv

        ctx_mock = _make_ctx("conv-specific", missing=["task.md", "walkthrough.md"])
        mock_build.return_value = ctx_mock

        mock_review.return_value = Verdict(
            status="approved", summary="OK", issues=[], overall_severity="none"
        )

        exit_code = main(
            [
                "review",
                "--conversation-id",
                "conv-specific",
                "--base-dir",
                "/override/path",
            ]
        )

        assert exit_code == 0
        mock_by_id.assert_called_once_with("conv-specific", base_dir=Path("/override/path"))

    def test_save_review_called_on_successful_review(self, mock_locator, mock_context, mock_review):
        """save_review must be called with correct arguments when review succeeds."""
        mock_latest, _ = mock_locator
        mock_build, mock_payload = mock_context

        conv = _make_conv("conv-save")
        mock_latest.return_value = conv

        ctx_mock = _make_ctx("conv-save", missing=["walkthrough.md"])
        mock_build.return_value = ctx_mock
        mock_payload.return_value = {"fake": "payload"}

        verdict = Verdict(status="approved", summary="S", issues=[], overall_severity="none")
        mock_review.return_value = verdict

        with patch("meridian.cli.save_review") as mock_save:
            exit_code = main(["review"])

        assert exit_code == 0
        mock_save.assert_called_once_with("conv-save", verdict, ["walkthrough.md"])

    def test_save_review_not_called_on_runtime_error(self, mock_locator, mock_context, mock_review):
        """save_review must NOT be called if run_review raises RuntimeError."""
        mock_latest, _ = mock_locator
        mock_build, mock_payload = mock_context

        conv = _make_conv("conv-no-save")
        mock_latest.return_value = conv

        ctx_mock = _make_ctx("conv-no-save", missing=[])
        mock_build.return_value = ctx_mock
        mock_payload.return_value = {"fake": "payload"}

        mock_review.side_effect = RuntimeError("Mocked API Error")

        with patch("meridian.cli.save_review") as mock_save:
            exit_code = main(["review"])

        assert exit_code == 2
        mock_save.assert_not_called()


# ---------------------------------------------------------------------------
# TestArtifactIndicator — _artifact_indicator helper
# ---------------------------------------------------------------------------


class TestArtifactIndicator:
    """_artifact_indicator renders presence/absence of each artifact."""

    def test_all_present(self):
        conv = _make_conv("x")
        result = _artifact_indicator(conv)
        assert "plan:✅" in result
        assert "task:✅" in result
        assert "walkthrough:✅" in result

    def test_all_missing(self):
        conv = _make_conv("x", has_plan=False, has_task=False, has_walkthrough=False)
        result = _artifact_indicator(conv)
        assert "plan:❌" in result
        assert "task:❌" in result
        assert "walkthrough:❌" in result

    def test_partial(self):
        conv = _make_conv("x", has_plan=True, has_task=False, has_walkthrough=True)
        result = _artifact_indicator(conv)
        assert "plan:✅" in result
        assert "task:❌" in result
        assert "walkthrough:✅" in result


# ---------------------------------------------------------------------------
# TestCliMenu — "menu" subcommand
# ---------------------------------------------------------------------------


class TestCliMenu:
    """Tests for the interactive 'menu' subcommand."""

    # Two fake conversations used across multiple tests.
    CONV_A = _make_conv("aaa-111")
    CONV_B = _make_conv("bbb-222", has_walkthrough=False)

    @pytest.fixture
    def mock_list(self):
        """Mock list_conversations to return CONV_A and CONV_B."""
        with patch("meridian.cli.list_conversations") as m:
            m.return_value = [self.CONV_A, self.CONV_B]
            yield m

    @pytest.fixture
    def mock_context(self):
        with (
            patch("meridian.cli.build_review_context") as mock_build,
            patch("meridian.cli.to_llm_payload") as mock_payload,
        ):
            yield mock_build, mock_payload

    @pytest.fixture
    def mock_run_review(self):
        with patch("meridian.cli.run_review") as m:
            yield m

    # --- empty list ---

    def test_empty_list_prints_error_and_exits_1(self, capsys):
        with patch("meridian.cli.list_conversations") as mock_list:
            mock_list.return_value = []
            exit_code = main(["menu"])
        assert exit_code == 1
        assert "No conversations found" in capsys.readouterr().err

    def test_empty_list_does_not_prompt_for_input(self, capsys):
        with (
            patch("meridian.cli.list_conversations") as mock_list,
            patch("meridian.cli.input") as mock_input,
        ):
            mock_list.return_value = []
            main(["menu"])
        mock_input.assert_not_called()

    # --- quit ---

    def test_q_quits_and_exits_0(self, mock_list, capsys):
        with patch("builtins.input", return_value="q"):
            exit_code = main(["menu"])
        assert exit_code == 0
        assert "Cancelled" in capsys.readouterr().out

    def test_Q_quits_and_exits_0(self, mock_list, capsys):
        with patch("builtins.input", return_value="Q"):
            exit_code = main(["menu"])
        assert exit_code == 0

    def test_quit_never_calls_review(self, mock_list, mock_run_review):
        with patch("builtins.input", return_value="q"):
            main(["menu"])
        mock_run_review.assert_not_called()

    # --- valid selection ---

    def test_valid_selection_1_runs_review_for_first_conv(
        self, mock_list, mock_context, mock_run_review, capsys
    ):
        """Selecting '1' reviews CONV_A."""
        mock_build, mock_payload = mock_context
        ctx_mock = _make_ctx("aaa-111")
        mock_build.return_value = ctx_mock
        mock_payload.return_value = {"k": "v"}
        mock_run_review.return_value = Verdict(
            status="approved", summary="OK", issues=[], overall_severity="none"
        )

        inputs = iter(["1", "q"])
        with patch("builtins.input", side_effect=inputs):
            exit_code = main(["menu"])

        assert exit_code == 0
        # build_review_context must have been called with CONV_A.
        mock_build.assert_called_once_with(self.CONV_A)
        mock_run_review.assert_called_once_with({"k": "v"})

    def test_valid_selection_2_runs_review_for_second_conv(
        self, mock_list, mock_context, mock_run_review
    ):
        """Selecting '2' reviews CONV_B."""
        mock_build, mock_payload = mock_context
        ctx_mock = _make_ctx("bbb-222", missing=["walkthrough.md"])
        mock_build.return_value = ctx_mock
        mock_payload.return_value = {"k": "v2"}
        mock_run_review.return_value = Verdict(
            status="changes_requested",
            summary="Needs work",
            issues=[ScoredIssue("x", "moderate")],
            overall_severity="moderate",
        )

        inputs = iter(["2", "q"])
        with patch("builtins.input", side_effect=inputs):
            exit_code = main(["menu"])

        assert exit_code == 0
        mock_build.assert_called_once_with(self.CONV_B)

    # --- invalid input then valid ---

    def test_invalid_then_valid_succeeds(self, mock_list, mock_context, mock_run_review):
        """Non-numeric input followed by valid selection should succeed."""
        mock_build, mock_payload = mock_context
        ctx_mock = _make_ctx("aaa-111")
        mock_build.return_value = ctx_mock
        mock_payload.return_value = {}
        mock_run_review.return_value = Verdict(
            status="approved", summary="OK", issues=[], overall_severity="none"
        )

        inputs = iter(["abc", "1", "q"])
        with patch("builtins.input", side_effect=inputs):
            exit_code = main(["menu"])

        assert exit_code == 0
        mock_build.assert_called_once_with(self.CONV_A)

    def test_out_of_range_then_valid_succeeds(self, mock_list, mock_context, mock_run_review):
        """Out-of-range number followed by valid selection should succeed."""
        mock_build, mock_payload = mock_context
        ctx_mock = _make_ctx("bbb-222", missing=["walkthrough.md"])
        mock_build.return_value = ctx_mock
        mock_payload.return_value = {}
        mock_run_review.return_value = Verdict(
            status="approved", summary="OK", issues=[], overall_severity="none"
        )

        inputs = iter(["99", "2", "q"])
        with patch("builtins.input", side_effect=inputs):
            exit_code = main(["menu"])

        assert exit_code == 0
        mock_build.assert_called_once_with(self.CONV_B)

    # --- out of range ---

    def test_out_of_range_number_re_prompts(self, mock_list, capsys):
        """An out-of-range number (then quit) should display an error and re-prompt."""
        inputs = iter(["99", "q"])
        with patch("builtins.input", side_effect=inputs):
            exit_code = main(["menu"])
        assert exit_code == 0  # quit after re-prompt
        captured = capsys.readouterr()
        assert "out of range" in captured.out.lower() or "range" in captured.out.lower()

    # --- 5 invalid attempts ---

    def test_five_invalid_attempts_gives_up_with_exit_1(self, mock_list, mock_run_review):
        """Five consecutive invalid inputs must exhaust attempts and return 1."""
        with patch("builtins.input", side_effect=["bad"] * 5):
            exit_code = main(["menu"])
        assert exit_code == 1
        mock_run_review.assert_not_called()

    def test_five_invalid_attempts_prints_giving_up_message(self, mock_list, capsys):
        with patch("builtins.input", side_effect=["bad"] * 5):
            main(["menu"])
        captured = capsys.readouterr()
        # Giving-up message goes to stderr.
        assert "giving up" in captured.err.lower() or "too many" in captured.err.lower()

    def test_five_out_of_range_gives_up(self, mock_list, mock_run_review):
        """Five out-of-range numbers must exhaust attempts and return 1."""
        with patch("builtins.input", side_effect=["99"] * 5):
            exit_code = main(["menu"])
        assert exit_code == 1
        mock_run_review.assert_not_called()

    # --- conversation list is printed ---

    def test_conversations_listed_before_prompt(self, mock_list, capsys):
        """The numbered list of conversations must be printed before prompting."""
        with patch("builtins.input", return_value="q"):
            main(["menu"])
        out = capsys.readouterr().out
        assert "aaa-111" in out
        assert "bbb-222" in out
        # Numbers must appear.
        assert "[1]" in out
        assert "[2]" in out

    def test_artifact_indicators_shown_in_list(self, mock_list, capsys):
        """Each conversation line must include the artifact presence indicators."""
        with patch("builtins.input", return_value="q"):
            main(["menu"])
        out = capsys.readouterr().out
        # CONV_B has no walkthrough — its line should show walkthrough:❌
        assert "walkthrough:❌" in out

    # --- base-dir forwarded ---

    def test_base_dir_forwarded_to_list_conversations(self):
        """--base-dir must be forwarded to list_conversations."""
        with patch("meridian.cli.list_conversations") as mock_list:
            mock_list.return_value = []
            main(["menu", "--base-dir", "/custom/path"])
        mock_list.assert_called_once_with(Path("/custom/path"))


# ---------------------------------------------------------------------------
# TestDefaultsToMenu — bare invocation falls through to menu behavior
# ---------------------------------------------------------------------------


class TestDefaultsToMenu:
    """main([]) and main() with empty sys.argv[1:] both trigger menu mode."""

    def test_empty_args_triggers_menu_path(self):
        """main([]) must behave identically to main(['menu'])."""
        with (
            patch("meridian.cli.list_conversations") as mock_list,
            patch("builtins.input", return_value="q"),
        ):
            mock_list.return_value = []
            # Triggers menu → empty list → returns 1.
            exit_code = main([])
        assert exit_code == 1  # no conversations → exit 1
        mock_list.assert_called_once()

    def test_empty_args_calls_list_conversations(self):
        """list_conversations must be called (not get_latest_conversation) for bare []."""
        with (
            patch("meridian.cli.list_conversations") as mock_list,
            patch("meridian.cli.get_latest_conversation") as mock_latest,
            patch("builtins.input", return_value="q"),
        ):
            mock_list.return_value = []
            main([])
        mock_list.assert_called_once()
        mock_latest.assert_not_called()

    def test_no_args_via_sys_argv(self, monkeypatch):
        """When sys.argv[1:] is empty, menu mode triggers."""
        monkeypatch.setattr(sys, "argv", ["meridian.cli"])
        with (
            patch("meridian.cli.list_conversations") as mock_list,
            patch("builtins.input", return_value="q"),
        ):
            mock_list.return_value = []
            exit_code = main()
        assert exit_code == 1
        mock_list.assert_called_once()

    def test_menu_command_explicit_same_as_default(self):
        """main(['menu']) and main([]) produce the same outcome."""
        shared_convs = [_make_conv("x-conv")]

        def _run(args):
            with (
                patch("meridian.cli.list_conversations", return_value=shared_convs),
                patch("builtins.input", return_value="q"),
            ):
                return main(args)

        assert _run([]) == _run(["menu"])


# ---------------------------------------------------------------------------
# TestCliHistory — "history" subcommand
# ---------------------------------------------------------------------------


class TestCliHistory:
    """Tests for the 'history' CLI command."""

    @pytest.fixture
    def mock_get_history(self):
        with patch("meridian.cli.get_history") as mock_get:
            yield mock_get

    @pytest.fixture(autouse=True)
    def mock_interactive_session(self):
        with patch("meridian.cli._interactive_session") as m:
            m.return_value = 0
            yield m

    def test_history_empty_case(self, mock_get_history, capsys):
        """When history is empty, print a message and exit 0."""
        mock_get_history.return_value = []

        exit_code = main(["history"])

        assert exit_code == 0
        captured = capsys.readouterr()
        assert "No review history found." in captured.out
        mock_get_history.assert_called_once_with(conversation_id=None, limit=None)

    def test_history_shows_records(self, mock_get_history, capsys):
        """Verify the printed format of history records."""
        records = [
            ReviewRecord(
                id=2,
                conversation_id="conv-456",
                timestamp="2026-07-06T10:00:00+00:00",
                status="rejected",
                summary="Security issues found.",
                issues=[
                    {"text": "Issue A", "severity": "minor"},
                    {"text": "Issue B", "severity": "minor"},
                ],
                missing_artifacts=["walkthrough.md"],
                overall_severity="critical",
            ),
            ReviewRecord(
                id=1,
                conversation_id="conv-123",
                timestamp="2026-07-06T09:00:00+00:00",
                status="approved",
                summary="Looks solid.",
                issues=[],
                missing_artifacts=[],
                overall_severity="none",
            ),
        ]
        mock_get_history.return_value = records

        exit_code = main(["history", "--conversation-id", "conv-specific", "--limit", "10"])

        assert exit_code == 0
        captured = capsys.readouterr()
        # Verify both records are printed.
        assert "conv-456" in captured.out
        assert "❌ REJECTED (Overall Severity: 🔴 CRITICAL) — 2 issues" in captured.out
        assert "Security issues found." in captured.out

        assert "conv-123" in captured.out
        assert "✅ APPROVED (Overall Severity: ⚪ NONE) — No issues" in captured.out
        assert "Looks solid." in captured.out

        mock_get_history.assert_called_once_with(conversation_id="conv-specific", limit=10)


# ---------------------------------------------------------------------------
# TestCliInteractiveSession
# ---------------------------------------------------------------------------


class TestCliInteractiveSession:
    """Tests verifying the continuous interactive session loop behavior."""

    CONV_1 = _make_conv("conv-xx")
    CONV_2 = _make_conv("conv-yy")

    @pytest.fixture
    def mock_list(self):
        with patch("meridian.cli.list_conversations") as m:
            m.return_value = [self.CONV_1, self.CONV_2]
            yield m

    def test_session_loops_back_after_approved_verdict(self, mock_list, capsys):
        """Approved verdict (exit 0) should print lists again and loop back to input."""
        # Loop back twice: select '1' (approved), select '2' (approved), select 'q' (exit 0).
        inputs = iter(["1", "2", "q"])

        with (
            patch("meridian.cli._run_review_for_conversation", return_value=0) as mock_review,
            patch("builtins.input", side_effect=inputs),
        ):
            exit_code = main(["menu"])

        assert exit_code == 0
        assert mock_review.call_count == 2
        # list_conversations should be called for each loop iteration (3 total: 2 reviews + 1 final quit)
        assert mock_list.call_count == 3
        captured = capsys.readouterr()
        # "Available conversations:" should be printed thrice
        assert captured.out.count("Available conversations:") == 3

    def test_session_loops_back_after_changes_requested_or_rejected(self, mock_list, capsys):
        """Changes requested or rejected verdict (exit 1) should print lists and loop back."""
        # Loop back twice: select '1' (exit 1), select '2' (exit 1), select 'q' (exit 0).
        inputs = iter(["1", "2", "q"])

        with (
            patch("meridian.cli._run_review_for_conversation", return_value=1) as mock_review,
            patch("builtins.input", side_effect=inputs),
        ):
            exit_code = main(["menu"])

        assert exit_code == 0
        assert mock_review.call_count == 2
        assert mock_list.call_count == 3
        captured = capsys.readouterr()
        assert captured.out.count("Available conversations:") == 3

    def test_session_exits_immediately_on_exit_code_2(self, mock_list, capsys):
        """Tool/LLM failure (exit 2) must exit the interactive session immediately."""
        # Input '1' (which returns exit code 2). We provide another '2' just in case it didn't exit.
        inputs = iter(["1", "2"])

        with (
            patch("meridian.cli._run_review_for_conversation", return_value=2) as mock_review,
            patch("builtins.input", side_effect=inputs),
        ):
            exit_code = main(["menu"])

        assert exit_code == 2
        assert mock_review.call_count == 1
        assert mock_list.call_count == 1
        captured = capsys.readouterr()
        assert captured.out.count("Available conversations:") == 1

    def test_session_exits_cleanly_on_q(self, mock_list, capsys):
        """Session exits cleanly (exit 0) when 'q' is entered."""
        with patch("builtins.input", return_value="q"):
            exit_code = main(["menu"])
        assert exit_code == 0
        captured = capsys.readouterr()
        assert "Cancelled" in captured.out

    def test_review_command_chains_into_session_afterward(self, capsys):
        """'review' command with valid conversation ID reviews first then chains into menu loop."""
        conv = _make_conv("conv-spec")

        inputs = iter(["q"])  # session loop will immediately quit on 'q'

        with (
            patch("meridian.cli.get_conversation_by_id", return_value=conv) as mock_by_id,
            patch("meridian.cli._run_review_for_conversation", return_value=0) as mock_review,
            patch("meridian.cli.list_conversations", return_value=[conv]) as mock_list,
            patch("builtins.input", side_effect=inputs),
        ):
            exit_code = main(["review", "--conversation-id", "conv-spec"])

        assert exit_code == 0
        mock_by_id.assert_called_once()
        mock_review.assert_called_once_with(conv)
        # Verify it entered the session loop
        mock_list.assert_called_once()

    def test_history_command_chains_into_session_afterward(self, capsys):
        """'history' command displays history then chains into menu loop."""
        inputs = iter(["q"])

        with (
            patch("meridian.cli.get_history", return_value=[]) as mock_get_history,
            patch("meridian.cli.list_conversations", return_value=[]) as mock_list,
            patch("builtins.input", side_effect=inputs),
        ):
            exit_code = main(["history"])

        assert exit_code == 1  # empty conversation list returns 1 inside session loop
        mock_get_history.assert_called_once()
        mock_list.assert_called_once()

    def test_five_invalid_attempts_terminates_whole_program(self, mock_list, capsys):
        """Five invalid attempts in one round terminates the session with exit 1."""
        with patch("builtins.input", side_effect=["bad"] * 5):
            exit_code = main(["menu"])
        assert exit_code == 1
        captured = capsys.readouterr()
        assert "giving up" in captured.err.lower()


class TestCliNonInteractiveAndNoLoop:
    """Tests for --no-loop and non-interactive auto-detection behavior."""

    @pytest.fixture
    def mock_locator(self):
        with (
            patch("meridian.cli.get_latest_conversation") as mock_latest,
            patch("meridian.cli.get_conversation_by_id") as mock_by_id,
        ):
            yield mock_latest, mock_by_id

    @pytest.fixture
    def mock_context(self):
        with (
            patch("meridian.cli.build_review_context") as mock_build,
            patch("meridian.cli.to_llm_payload") as mock_payload,
        ):
            yield mock_build, mock_payload

    @pytest.fixture
    def mock_review(self):
        with patch("meridian.cli._run_review_for_conversation", return_value=0) as m:
            yield m

    def test_no_loop_flag_skips_session(self, mock_locator, mock_context, mock_review):
        """review --no-loop skips interactive session loop even if terminal is interactive."""
        mock_locator[0].return_value = _make_conv("conv-xx")
        mock_context[0].return_value = _make_ctx("conv-xx")

        with (
            patch("meridian.cli._is_interactive", return_value=True),
            patch("meridian.cli._interactive_session") as mock_session,
        ):
            exit_code = main(["review", "--no-loop"])

        assert exit_code == 0
        mock_review.assert_called_once()
        mock_session.assert_not_called()

    def test_non_interactive_skips_session_without_flag(
        self, mock_locator, mock_context, mock_review
    ):
        """Non-interactive terminal causes review to skip session loop even without --no-loop."""
        mock_locator[0].return_value = _make_conv("conv-xx")
        mock_context[0].return_value = _make_ctx("conv-xx")

        with (
            patch("meridian.cli._is_interactive", return_value=False),
            patch("meridian.cli._interactive_session") as mock_session,
        ):
            exit_code = main(["review"])

        assert exit_code == 0
        mock_review.assert_called_once()
        mock_session.assert_not_called()

    def test_non_interactive_menu_returns_error(self, capsys):
        """Non-interactive terminal causes menu to print error and return 1 without calling input."""
        with (
            patch("meridian.cli._is_interactive", return_value=False),
            patch("builtins.input") as mock_input,
        ):
            exit_code = main(["menu"])

        assert exit_code == 1
        mock_input.assert_not_called()
        captured = capsys.readouterr()
        assert "menu requires an interactive terminal" in captured.err

    def test_non_interactive_history_returns_0(self):
        """Non-interactive terminal causes history to return 0 without chaining into session loop."""
        with (
            patch("meridian.cli._is_interactive", return_value=False),
            patch("meridian.cli.get_history", return_value=[]) as mock_hist,
            patch("meridian.cli._interactive_session") as mock_session,
        ):
            exit_code = main(["history"])

        assert exit_code == 0
        mock_hist.assert_called_once()
        mock_session.assert_not_called()

    def test_stdout_stderr_reconfigure(self):
        """Verify main() reconfigures stdout/stderr to UTF-8 if reconfigure exists."""
        mock_stdout = MagicMock()
        mock_stderr = MagicMock()

        with (
            patch("sys.stdout", mock_stdout),
            patch("sys.stderr", mock_stderr),
            patch("meridian.cli._is_interactive", return_value=False),
            patch("meridian.cli.get_history", return_value=[]),
        ):
            main(["history"])

        mock_stdout.reconfigure.assert_called_once_with(encoding="utf-8", errors="replace")
        mock_stderr.reconfigure.assert_called_once_with(encoding="utf-8", errors="replace")

    def test_stdout_stderr_no_reconfigure_graceful(self):
        """Verify main() does not crash if stdout has no reconfigure attribute."""

        class DummyStream:
            def write(self, data):
                pass

            def flush(self):
                pass

        dummy_stdout = DummyStream()

        with (
            patch("sys.stdout", dummy_stdout),
            patch("meridian.cli._is_interactive", return_value=False),
            patch("meridian.cli.get_history", return_value=[]),
        ):
            # Should run without raising AttributeError
            exit_code = main(["history"])

        assert exit_code == 0


def test_version_flag_prints_package_version(capsys):
    from meridian import __version__

    with pytest.raises(SystemExit) as exc:
        main(["--version"])
    assert exc.value.code == 0
    assert capsys.readouterr().out.strip() == f"meridian {__version__}"
