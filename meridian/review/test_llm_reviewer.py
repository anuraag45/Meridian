"""
meridian/review/test_llm_reviewer.py
--------------------------------------
Pytest unit tests for ``llm_reviewer``.

All tests mock the Gemini client entirely — no real API calls are made.
The mock patches ``google.genai.Client`` so that:
  - No API key validation occurs inside the SDK.
  - ``client.models.generate_content`` returns a controlled fake response.

Run with::

    pytest meridian/review/test_llm_reviewer.py -v
"""

from __future__ import annotations

import json
from unittest.mock import MagicMock, patch

import pytest
from google.genai.errors import APIError

from meridian.parser.task_parser import TaskChecklist, TaskItem, TaskSection, TaskStatus
from meridian.review.llm_reviewer import (
    MODEL_NAME,
    GeminiProvider,
    ReviewProvider,
    ScoredIssue,
    Verdict,
    _apply_verdict_ceiling,
    _build_user_message,
    _incomplete_task_items,
    _parse_verdict,
    _render_evidence_check,
    _task_number_references,
    get_provider,
    review,
)

# ---------------------------------------------------------------------------
# Helpers
# ---------------------------------------------------------------------------


def _make_api_response(content: str) -> MagicMock:
    """
    Build a fake Gemini GenerateContentResponse object whose text property
    contains *content*.
    """
    response = MagicMock()
    response.text = content
    return response


def _valid_verdict_json(
    status: str = "approved",
    summary: str = "All checks passed.",
    issues: list[dict | str] | None = None,
) -> str:
    issues_list = []
    if issues:
        for item in issues:
            if isinstance(item, str):
                issues_list.append({"text": item, "severity": "minor"})
            else:
                issues_list.append(item)
    return json.dumps({"status": status, "summary": summary, "issues": issues_list})


# ---------------------------------------------------------------------------
# TestMissingApiKey
# ---------------------------------------------------------------------------


class TestMissingApiKey:
    """review() raises RuntimeError before touching the SDK when key is absent."""

    def test_missing_key_raises_runtime_error(self, monkeypatch):
        monkeypatch.delenv("GEMINI_API_KEY", raising=False)
        with pytest.raises(RuntimeError, match="GEMINI_API_KEY"):
            review({})

    def test_error_message_is_actionable(self, monkeypatch):
        monkeypatch.delenv("GEMINI_API_KEY", raising=False)
        with pytest.raises(RuntimeError) as exc_info:
            review({})
        msg = str(exc_info.value)
        # Must tell the user what to do, not just what went wrong.
        assert "export" in msg.lower() or "GEMINI_API_KEY" in msg

    def test_no_client_constructed_when_key_missing(self, monkeypatch):
        monkeypatch.delenv("GEMINI_API_KEY", raising=False)
        with patch("google.genai.Client") as mock_cls:
            with pytest.raises(RuntimeError):
                review({})
            mock_cls.assert_not_called()


# ---------------------------------------------------------------------------
# TestSuccessfulReview
# ---------------------------------------------------------------------------


class TestSuccessfulReview:
    """A valid structured response parses into the correct Verdict."""

    @pytest.fixture
    def mock_generate(self, monkeypatch):
        monkeypatch.setenv("GEMINI_API_KEY", "AIzaSyFakeKey")
        mock_client = MagicMock()
        with patch("meridian.review.llm_reviewer.genai.Client", return_value=mock_client):
            yield mock_client.models.generate_content

    def test_approved_verdict(self, mock_generate):
        mock_generate.return_value = _make_api_response(
            _valid_verdict_json("approved", "All good.", [])
        )
        result = review({})
        assert isinstance(result, Verdict)
        assert result.status == "approved"
        assert result.summary == "All good."
        assert result.issues == []

    def test_changes_requested_verdict(self, mock_generate):
        mock_generate.return_value = _make_api_response(
            _valid_verdict_json(
                "changes_requested",
                "Minor issues found.",
                ["Missing error handling in auth.py"],
            )
        )
        result = review({})
        assert result.status == "changes_requested"
        assert len(result.issues) == 1
        assert "auth.py" in result.issues[0].text

    def test_rejected_verdict(self, mock_generate):
        mock_generate.return_value = _make_api_response(
            _valid_verdict_json("rejected", "Critical security flaw.", ["SQL injection risk"])
        )
        result = review({})
        assert result.status == "rejected"

    def test_api_called_once_on_success(self, mock_generate):
        mock_generate.return_value = _make_api_response(_valid_verdict_json())
        review({})
        assert mock_generate.call_count == 1

    def test_correct_model_used(self, mock_generate):
        mock_generate.return_value = _make_api_response(_valid_verdict_json())
        review({})
        call_kwargs = mock_generate.call_args.kwargs
        assert call_kwargs.get("model") == MODEL_NAME

    def test_response_format_config(self, mock_generate):
        mock_generate.return_value = _make_api_response(_valid_verdict_json())
        review({})
        call_kwargs = mock_generate.call_args.kwargs
        config = call_kwargs.get("config")
        assert config is not None
        assert config.response_mime_type == "application/json"
        assert config.response_schema is not None


# ---------------------------------------------------------------------------
# TestRetryBehaviour
# ---------------------------------------------------------------------------


class TestRetryBehaviour:
    """Malformed response or API errors trigger a retry; logic matches spec."""

    @pytest.fixture
    def env(self, monkeypatch):
        monkeypatch.setenv("GEMINI_API_KEY", "AIzaSyFakeKey")

    def test_retry_succeeds_after_malformed_first_response(self, env):
        """First call returns bad JSON, second returns valid — review() succeeds."""
        good = _make_api_response(_valid_verdict_json("approved", "Retry worked.", []))
        bad = _make_api_response("THIS IS NOT JSON {{{")

        mock_client = MagicMock()
        mock_client.models.generate_content.side_effect = [bad, good]

        with patch("meridian.review.llm_reviewer.genai.Client", return_value=mock_client):
            result = review({})

        assert result.status == "approved"
        assert result.summary == "Retry worked."
        assert mock_client.models.generate_content.call_count == 2

    def test_malformed_on_both_calls_raises_runtime_error(self, env):
        """Both calls return bad JSON — review() raises RuntimeError."""
        bad = _make_api_response("{}")  # missing required fields

        mock_client = MagicMock()
        mock_client.models.generate_content.return_value = bad

        with patch("meridian.review.llm_reviewer.genai.Client", return_value=mock_client):
            with pytest.raises(RuntimeError, match="valid structured verdict"):
                review({})

        assert mock_client.models.generate_content.call_count == 2

    def test_invalid_status_triggers_retry(self, env):
        """A response with an out-of-enum status triggers the retry path."""
        bad_status = _make_api_response(
            json.dumps({"status": "maybe", "summary": "hmm", "issues": []})
        )
        good = _make_api_response(
            _valid_verdict_json("rejected", "After retry.", ["Security risk"])
        )

        mock_client = MagicMock()
        mock_client.models.generate_content.side_effect = [bad_status, good]

        with patch("meridian.review.llm_reviewer.genai.Client", return_value=mock_client):
            result = review({})

        assert result.status == "rejected"
        assert mock_client.models.generate_content.call_count == 2

    def test_exactly_one_retry_not_more(self, env):
        """Even if both calls fail, the API is called exactly twice — no more."""
        bad = _make_api_response("not json at all")

        mock_client = MagicMock()
        mock_client.models.generate_content.return_value = bad

        with patch("meridian.review.llm_reviewer.genai.Client", return_value=mock_client):
            with pytest.raises(RuntimeError):
                review({})

        assert mock_client.models.generate_content.call_count == 2

    def test_retry_succeeds_after_api_error(self, env):
        """First call raises APIError, second returns valid — review() succeeds."""
        body = {
            "error": {"message": "Resource exhausted", "code": 429, "status": "RESOURCE_EXHAUSTED"}
        }
        err = APIError(code=429, response_json=body)

        good = _make_api_response(_valid_verdict_json("approved", "Succeeded on retry.", []))

        mock_client = MagicMock()
        mock_client.models.generate_content.side_effect = [err, good]

        with (
            patch("meridian.review.llm_reviewer.genai.Client", return_value=mock_client),
            patch("meridian.review.llm_reviewer.time.sleep"),
        ):
            result = review({})

        assert result.status == "approved"
        assert result.summary == "Succeeded on retry."
        assert mock_client.models.generate_content.call_count == 2

    def test_api_error_on_both_calls_raises_runtime_error(self, env):
        """Both calls raise APIError — review() raises RuntimeError with details."""
        body = {
            "error": {"message": "Resource exhausted", "code": 429, "status": "RESOURCE_EXHAUSTED"}
        }
        err = APIError(code=429, response_json=body)

        mock_client = MagicMock()
        mock_client.models.generate_content.side_effect = [err, err]

        with (
            patch("meridian.review.llm_reviewer.genai.Client", return_value=mock_client),
            patch("meridian.review.llm_reviewer.time.sleep"),
        ):
            with pytest.raises(RuntimeError) as exc_info:
                review({})

        assert "APIError" in str(exc_info.value)
        assert "RESOURCE_EXHAUSTED" in str(exc_info.value)
        assert "Resource exhausted" in str(exc_info.value)
        assert mock_client.models.generate_content.call_count == 2

    def test_model_deprecation_error_raises_runtime_error(self, env):
        """Mock ClientError 404 indicating retired model - raised correctly in RuntimeError."""
        from google.genai.errors import ClientError

        body = {
            "error": {
                "message": "models/gemini-2.5-flash is no longer available",
                "code": 404,
                "status": "NOT_FOUND",
            }
        }
        err = ClientError(code=404, response_json=body)

        mock_client = MagicMock()
        mock_client.models.generate_content.side_effect = [err, err]

        with patch("meridian.review.llm_reviewer.genai.Client", return_value=mock_client):
            with pytest.raises(RuntimeError) as exc_info:
                review({})

        assert "ClientError" in str(exc_info.value)
        assert "404" in str(exc_info.value)
        assert "no longer available" in str(exc_info.value)
        assert mock_client.models.generate_content.call_count == 1  # not retryable

    def test_rate_limit_retry_waits_before_second_call(self, env):
        body = {"error": {"message": "slow down", "code": 429, "status": "RESOURCE_EXHAUSTED"}}
        good = _make_api_response(_valid_verdict_json("approved", "ok", []))
        mock_client = MagicMock()
        mock_client.models.generate_content.side_effect = [
            APIError(code=429, response_json=body),
            good,
        ]
        with (
            patch("meridian.review.llm_reviewer.genai.Client", return_value=mock_client),
            patch("meridian.review.llm_reviewer.time.sleep") as sleep,
        ):
            review({})
        sleep.assert_called_once_with(2.0)

    def test_unavailable_503_retries_with_backoff(self, env):
        body = {"error": {"message": "overloaded", "code": 503, "status": "UNAVAILABLE"}}
        err = APIError(code=503, response_json=body)
        mock_client = MagicMock()
        mock_client.models.generate_content.side_effect = [err, err]
        with (
            patch("meridian.review.llm_reviewer.genai.Client", return_value=mock_client),
            patch("meridian.review.llm_reviewer.time.sleep") as sleep,
        ):
            with pytest.raises(RuntimeError, match="UNAVAILABLE"):
                review({})
        assert sleep.call_count == 1
        assert mock_client.models.generate_content.call_count == 2

    @pytest.mark.parametrize("code", [400, 401, 403])
    def test_auth_and_request_errors_are_not_retried(self, env, code):
        from google.genai.errors import ClientError

        err = ClientError(
            code=code, response_json={"error": {"message": "bad", "code": code, "status": "X"}}
        )
        mock_client = MagicMock()
        mock_client.models.generate_content.side_effect = [err, err]
        with patch("meridian.review.llm_reviewer.genai.Client", return_value=mock_client):
            with pytest.raises(RuntimeError):
                review({})
        assert mock_client.models.generate_content.call_count == 1


# ---------------------------------------------------------------------------
# TestMissingArtifactsInPrompt
# ---------------------------------------------------------------------------


class TestMissingArtifactsInPrompt:
    """missing_artifacts content appears in the user message sent to the model."""

    @pytest.fixture
    def mock_generate(self, monkeypatch):
        monkeypatch.setenv("GEMINI_API_KEY", "AIzaSyFakeKey")
        mock_client = MagicMock()
        with patch("meridian.review.llm_reviewer.genai.Client", return_value=mock_client):
            yield mock_client.models.generate_content

    def _get_user_message(self, mock_generate) -> str:
        """Extract the contents argument from the last API call."""
        call_kwargs = mock_generate.call_args.kwargs
        return call_kwargs.get("contents", "")

    def test_missing_artifacts_appear_in_user_message(self, mock_generate):
        mock_generate.return_value = _make_api_response(_valid_verdict_json())
        payload = {
            "conversation_id": "test-conv",
            "plan": None,
            "tasks": None,
            "walkthrough": None,
            "missing_artifacts": ["implementation_plan.md", "task.md", "walkthrough.md"],
        }
        review(payload)
        user_msg = self._get_user_message(mock_generate)
        assert "implementation_plan.md" in user_msg
        assert "task.md" in user_msg
        assert "walkthrough.md" in user_msg

    def test_missing_artifacts_warning_prominent(self, mock_generate):
        mock_generate.return_value = _make_api_response(_valid_verdict_json())
        payload = {
            "conversation_id": "x",
            "plan": None,
            "tasks": None,
            "walkthrough": None,
            "missing_artifacts": ["walkthrough.md"],
        }
        review(payload)
        user_msg = self._get_user_message(mock_generate)
        # The warning must appear BEFORE the JSON payload.
        warning_pos = user_msg.find("MISSING")
        json_pos = user_msg.find("```json")
        assert warning_pos != -1, "No MISSING warning found in user message"
        assert warning_pos < json_pos, "Warning must precede the JSON block"

    def test_no_warning_when_no_missing_artifacts(self, mock_generate):
        mock_generate.return_value = _make_api_response(_valid_verdict_json())
        payload = {
            "conversation_id": "full",
            "plan": {"title": "Test"},
            "tasks": {},
            "walkthrough": {},
            "missing_artifacts": [],
        }
        review(payload)
        user_msg = self._get_user_message(mock_generate)
        assert "MISSING" not in user_msg

    def test_payload_json_included_in_user_message(self, mock_generate):
        mock_generate.return_value = _make_api_response(_valid_verdict_json())
        payload = {
            "conversation_id": "unique-id-xyz",
            "plan": None,
            "tasks": None,
            "walkthrough": None,
            "missing_artifacts": [],
        }
        review(payload)
        user_msg = self._get_user_message(mock_generate)
        assert "unique-id-xyz" in user_msg


# ---------------------------------------------------------------------------
# TestParseVerdict (unit tests for the internal helper)
# ---------------------------------------------------------------------------


class TestParseVerdict:
    """_parse_verdict handles valid and invalid inputs correctly."""

    def test_valid_approved(self):
        v = _parse_verdict(_valid_verdict_json("approved", "Looks good.", []))
        assert v.status == "approved"
        assert v.summary == "Looks good."
        assert v.issues == []

    def test_valid_with_issues(self):
        v = _parse_verdict(
            json.dumps(
                {
                    "status": "changes_requested",
                    "summary": "Some issues.",
                    "issues": [
                        {"text": "Issue A", "severity": "minor"},
                        {"text": "Issue B", "severity": "minor"},
                    ],
                }
            )
        )
        assert len(v.issues) == 2
        assert v.issues[0].text == "Issue A"
        assert v.issues[0].severity == "minor"

    def test_invalid_json_raises_value_error(self):
        with pytest.raises(ValueError, match="not valid JSON"):
            _parse_verdict("not json {{{")

    def test_missing_status_field_raises_value_error(self):
        with pytest.raises(ValueError, match="status"):
            _parse_verdict(json.dumps({"summary": "x", "issues": []}))

    def test_missing_summary_field_raises_value_error(self):
        with pytest.raises(ValueError, match="summary"):
            _parse_verdict(json.dumps({"status": "approved", "issues": []}))

    def test_missing_issues_field_raises_value_error(self):
        with pytest.raises(ValueError, match="issues"):
            _parse_verdict(json.dumps({"status": "approved", "summary": "x"}))

    def test_invalid_status_value_raises_value_error(self):
        with pytest.raises(ValueError, match="status"):
            _parse_verdict(json.dumps({"status": "uncertain", "summary": "x", "issues": []}))

    def test_issues_not_list_raises_value_error(self):
        with pytest.raises(ValueError, match="issues"):
            _parse_verdict(json.dumps({"status": "approved", "summary": "x", "issues": "oops"}))


# ---------------------------------------------------------------------------
# TestBuildUserMessage (unit tests for the prompt-construction helper)
# ---------------------------------------------------------------------------


class TestBuildUserMessage:
    """_build_user_message produces correctly structured prompt text."""

    def test_payload_json_present(self):
        payload = {"conversation_id": "abc", "missing_artifacts": []}
        msg = _build_user_message(payload)
        assert "abc" in msg
        assert "```json" in msg

    def test_missing_artifacts_warning_present(self):
        payload = {"missing_artifacts": ["task.md"]}
        msg = _build_user_message(payload)
        assert "task.md" in msg
        assert "MISSING" in msg

    def test_no_warning_when_list_empty(self):
        payload = {"missing_artifacts": []}
        msg = _build_user_message(payload)
        assert "MISSING" not in msg

    def test_warning_before_json_block(self):
        payload = {"missing_artifacts": ["walkthrough.md"]}
        msg = _build_user_message(payload)
        assert msg.index("MISSING") < msg.index("```json")


# ---------------------------------------------------------------------------
# TestEvidenceCheckInUserMessage
# ---------------------------------------------------------------------------


class TestEvidenceCheckInUserMessage:
    """
    The TEXT EVIDENCE CHECK block is rendered in _build_user_message and
    appears BEFORE the missing-artifacts warning and the JSON payload.
    """

    def _payload_with_evidence(
        self,
        evidence_check: list[dict],
        missing: list[str] | None = None,
    ) -> dict:
        return {
            "conversation_id": "test-conv",
            "plan": None,
            "walkthrough": None,
            "missing_artifacts": missing or [],
            "evidence_check": evidence_check,
        }

    # --- _render_evidence_check unit tests ---

    def test_render_empty_list_returns_empty_string(self):
        assert _render_evidence_check([]) == ""

    def test_render_demonstrated_shows_checkmark(self):
        result = _render_evidence_check([{"command": "pytest tests/ -v", "demonstrated": True}])
        assert "MENTION" in result
        assert "pytest tests/ -v" in result

    def test_render_not_demonstrated_shows_x(self):
        result = _render_evidence_check([{"command": "black --check app/", "demonstrated": False}])
        assert "NOT FOUND" in result
        assert "black --check app/" in result
        assert "NOT FOUND" in result

    def test_render_header_present(self):
        result = _render_evidence_check([{"command": "ruff check .", "demonstrated": False}])
        assert "TEXT EVIDENCE CHECK" in result

    def test_render_multiple_commands(self):
        items = [
            {"command": "pytest tests/ -v", "demonstrated": True},
            {"command": "black --check app/", "demonstrated": False},
            {"command": "ruff check app/", "demonstrated": False},
        ]
        result = _render_evidence_check(items)
        assert "pytest tests/ -v" in result
        assert "black --check app/" in result
        assert "ruff check app/" in result
        assert result.count("MENTION") == 1
        assert result.count("NOT FOUND") == 2

    # --- integration with _build_user_message ---

    def test_evidence_check_block_appears_in_message(self):
        payload = self._payload_with_evidence(
            [{"command": "pytest tests/ -v", "demonstrated": True}]
        )
        msg = _build_user_message(payload)
        assert "TEXT EVIDENCE CHECK" in msg
        assert "pytest tests/ -v" in msg

    def test_evidence_check_before_json_block(self):
        payload = self._payload_with_evidence(
            [{"command": "pytest tests/ -v", "demonstrated": True}]
        )
        msg = _build_user_message(payload)
        check_pos = msg.index("TEXT EVIDENCE CHECK")
        json_pos = msg.index("```json")
        assert check_pos < json_pos

    def test_evidence_check_before_missing_artifacts_warning(self):
        """TEXT EVIDENCE CHECK must precede the ⚠️ MISSING ARTIFACTS warning."""
        payload = self._payload_with_evidence(
            [{"command": "mypy .", "demonstrated": False}],
            missing=["walkthrough.md"],
        )
        msg = _build_user_message(payload)
        check_pos = msg.index("TEXT EVIDENCE CHECK")
        missing_pos = msg.index("MISSING")
        json_pos = msg.index("```json")
        assert check_pos < missing_pos < json_pos

    def test_no_commands_fallback_message_shown(self):
        """When evidence_check is empty, a clear fallback notice is shown."""
        payload = self._payload_with_evidence([])
        msg = _build_user_message(payload)
        assert "No specific verification commands" in msg

    def test_demonstrated_true_renders_checkmark_in_full_message(self):
        payload = self._payload_with_evidence(
            [{"command": "pytest tests/ -v", "demonstrated": True}]
        )
        msg = _build_user_message(payload)
        assert "MENTION" in msg

    def test_not_demonstrated_renders_x_in_full_message(self):
        payload = self._payload_with_evidence(
            [{"command": "black --check app/", "demonstrated": False}]
        )
        msg = _build_user_message(payload)
        assert "NOT FOUND" in msg
        assert "NOT FOUND" in msg


# ---------------------------------------------------------------------------
# TestVerdictCeiling
# ---------------------------------------------------------------------------


class TestVerdictCeiling:
    """Deterministic verdict ceiling rules when plan or task is missing."""

    def test_verdict_capped_when_plan_missing(self):
        v = Verdict(status="approved", summary="Solid changes.", issues=[])
        payload = {"missing_artifacts": ["implementation_plan.md"]}
        capped = _apply_verdict_ceiling(v, payload)
        assert capped.status == "changes_requested"
        assert len(capped.issues) == 1
        assert "implementation_plan.md was not available" in capped.issues[0].text
        assert capped.issues[0].severity == "critical"

    def test_verdict_capped_when_task_missing(self):
        v = Verdict(status="approved", summary="Solid changes.", issues=[])
        payload = {"missing_artifacts": ["task.md"]}
        capped = _apply_verdict_ceiling(v, payload)
        assert capped.status == "changes_requested"
        assert len(capped.issues) == 1
        assert "task.md was not available" in capped.issues[0].text
        assert capped.issues[0].severity == "critical"

    def test_verdict_capped_when_both_missing(self):
        v = Verdict(status="approved", summary="Solid.", issues=[])
        payload = {"missing_artifacts": ["implementation_plan.md", "task.md"]}
        capped = _apply_verdict_ceiling(v, payload)
        assert capped.status == "changes_requested"
        assert len(capped.issues) == 1
        assert "implementation_plan.md and task.md were not available" in capped.issues[0].text
        assert capped.issues[0].severity == "critical"

    def test_verdict_not_modified_when_already_changes_requested_or_rejected(self):
        # changes_requested
        v1 = Verdict(
            status="changes_requested",
            summary="Plan violation.",
            issues=[ScoredIssue("Old issue", "minor")],
        )
        payload = {"missing_artifacts": ["implementation_plan.md"]}
        res1 = _apply_verdict_ceiling(v1, payload)
        assert res1.status == "changes_requested"
        assert len(res1.issues) == 1
        assert res1.issues[0].text == "Old issue"

        # rejected
        v2 = Verdict(
            status="rejected", summary="Security risk.", issues=[ScoredIssue("Malware", "critical")]
        )
        res2 = _apply_verdict_ceiling(v2, payload)
        assert res2.status == "rejected"
        assert len(res2.issues) == 1
        assert res2.issues[0].text == "Malware"

    def test_verdict_not_modified_when_nothing_is_missing(self):
        v = Verdict(status="approved", summary="Perfect.", issues=[])
        payload = {"missing_artifacts": []}
        capped = _apply_verdict_ceiling(v, payload)
        assert capped.status == "approved"
        assert capped.issues == []

    def test_existing_issues_preserved_when_capped(self):
        v = Verdict(
            status="approved",
            summary="Almost perfect.",
            issues=[ScoredIssue("Warning: undocumented func.", "minor")],
        )
        payload = {"missing_artifacts": ["task.md"]}
        capped = _apply_verdict_ceiling(v, payload)
        assert capped.status == "changes_requested"
        assert len(capped.issues) == 2
        assert capped.issues[0].text == "Warning: undocumented func."
        assert capped.issues[0].severity == "minor"
        assert "task.md was not available" in capped.issues[1].text
        assert capped.issues[1].severity == "critical"

    def test_duplicate_missing_artifact_issue_is_filtered(self):
        v = Verdict(
            status="approved",
            summary="Approved.",
            issues=[
                ScoredIssue(
                    "The implementation_plan.md and task.md artifacts were not provided, which prevents...",
                    "critical",
                )
            ],
        )
        payload = {"missing_artifacts": ["implementation_plan.md", "task.md"]}
        result = _apply_verdict_ceiling(v, payload)
        assert result.status == "changes_requested"
        assert len(result.issues) == 1
        assert (
            "Verdict capped at 'changes_requested': implementation_plan.md and task.md were not available"
            in result.issues[0].text
        )
        assert result.issues[0].severity == "critical"

    def test_unrelated_filename_mention_not_filtered(self):
        v = Verdict(
            status="approved",
            summary="Approved.",
            issues=[
                ScoredIssue(
                    "implementation_plan.md correctly describes the auth flow and matches the code.",
                    "minor",
                )
            ],
        )
        payload = {"missing_artifacts": ["implementation_plan.md"]}
        result = _apply_verdict_ceiling(v, payload)
        assert result.status == "changes_requested"
        assert len(result.issues) == 2
        assert (
            result.issues[0].text
            == "implementation_plan.md correctly describes the auth flow and matches the code."
        )
        assert (
            "Verdict capped at 'changes_requested': implementation_plan.md was not available"
            in result.issues[1].text
        )
        assert result.issues[1].severity == "critical"

    def test_real_unrelated_issue_preserved_alongside_duplicate(self):
        v = Verdict(
            status="approved",
            summary="Approved.",
            issues=[
                ScoredIssue(
                    "The implementation_plan.md file is missing from the brain directory.",
                    "critical",
                ),
                ScoredIssue(
                    "Unsafe shell execution with user input was identified in api.py.", "critical"
                ),
            ],
        )
        payload = {"missing_artifacts": ["implementation_plan.md"]}
        result = _apply_verdict_ceiling(v, payload)
        assert result.status == "changes_requested"
        assert len(result.issues) == 2
        assert (
            result.issues[0].text
            == "Unsafe shell execution with user input was identified in api.py."
        )
        assert (
            "Verdict capped at 'changes_requested': implementation_plan.md was not available"
            in result.issues[1].text
        )
        assert result.issues[1].severity == "critical"


# ---------------------------------------------------------------------------
# TestTaskCompletionContradiction
# ---------------------------------------------------------------------------


class TestTaskCompletionContradiction:
    """Deterministic verification check for task checklist completion contradictions."""

    def _dict_checklist(self, items: list[dict]) -> dict:
        """Create a mock serialized tasks dictionary."""
        return {"title": "Mock Tasks", "sections": [{"title": "Section 1", "items": items}]}

    def _obj_checklist(self, items: list[TaskItem]) -> TaskChecklist:
        """Create a mock live TaskChecklist object."""
        return TaskChecklist(
            title="Mock Tasks", sections=[TaskSection(title="Section 1", items=items)]
        )

    def test_nested_incomplete_item_detected(self):
        # A completed top-level task with a pending child task
        child = TaskItem(text="Child Task", status=TaskStatus.PENDING, depth=1)
        parent = TaskItem(text="Parent Task", status=TaskStatus.DONE, depth=0, children=[child])
        tasks_obj = self._obj_checklist([parent])

        # Test object walking
        incomplete_list = _incomplete_task_items(tasks_obj)
        assert incomplete_list == ["[pending] Child Task"]

        # Test dict walking
        tasks_dict = {
            "sections": [
                {
                    "items": [
                        {
                            "text": "Parent Task",
                            "status": "done",
                            "children": [
                                {"text": "Child Task", "status": "pending", "children": []}
                            ],
                        }
                    ]
                }
            ]
        }
        incomplete_dict = _incomplete_task_items(tasks_dict)
        assert incomplete_dict == ["[pending] Child Task"]

    def test_all_done_tasks_produce_no_fact_block_and_no_ceiling_change(self):
        parent = TaskItem(text="All Done Parent", status=TaskStatus.DONE, depth=0)
        tasks_obj = self._obj_checklist([parent])
        assert _incomplete_task_items(tasks_obj) == []

        v = Verdict(status="approved", summary="OK", issues=[])
        payload = {
            "tasks": {"sections": [{"items": [{"text": "D", "status": "done", "children": []}]}]}
        }
        res = _apply_verdict_ceiling(v, payload)
        assert res.status == "approved"
        assert res.issues == []

    def test_ceiling_caps_approved_to_changes_requested_when_incomplete_items_exist(self):
        v = Verdict(status="approved", summary="Approved summary.", issues=[])
        payload = {
            "tasks": self._dict_checklist(
                [{"text": "Task A", "status": "in_progress", "children": []}]
            )
        }
        res = _apply_verdict_ceiling(v, payload)
        assert res.status == "changes_requested"
        assert len(res.issues) == 1
        assert (
            "Verdict capped at 'changes_requested': the following task checklist items were not completed: '[in_progress] Task A'."
            in res.issues[0].text
        )
        assert res.issues[0].severity == "critical"

    def test_existing_near_duplicate_llm_issue_is_filtered(self):
        v = Verdict(
            status="approved",
            summary="Approved.",
            issues=[
                ScoredIssue("Database migrations task is in_progress", "moderate"),
                ScoredIssue("Some unrelated security issue.", "critical"),
            ],
        )
        payload = {
            "tasks": self._dict_checklist(
                [{"text": "Database migrations task", "status": "in_progress", "children": []}]
            )
        }
        res = _apply_verdict_ceiling(v, payload)
        assert res.status == "changes_requested"
        # The duplicate issue is filtered out. The unrelated issue is preserved.
        assert len(res.issues) == 2
        assert res.issues[0].text == "Some unrelated security issue."
        assert (
            "the following task checklist items were not completed: '[in_progress] Database migrations task'"
            in res.issues[1].text
        )
        assert res.issues[1].severity == "critical"

    def test_already_changes_requested_verdict_untouched(self):
        v = Verdict(
            status="changes_requested",
            summary="Plan violation",
            issues=[ScoredIssue("Missing documentation", "minor")],
        )
        payload = {
            "tasks": self._dict_checklist(
                [{"text": "Subtask", "status": "pending", "children": []}]
            )
        }
        res = _apply_verdict_ceiling(v, payload)
        assert res.status == "changes_requested"
        assert len(res.issues) == 1
        assert res.issues[0].text == "Missing documentation"

    def test_tasks_none_does_not_crash(self):
        v = Verdict(status="approved", summary="Approved.", issues=[])
        payload = {"tasks": None, "missing_artifacts": ["task.md"]}
        res = _apply_verdict_ceiling(v, payload)
        # Should not crash. Capped to changes_requested due to missing task.md
        assert res.status == "changes_requested"
        assert len(res.issues) == 1
        assert "task.md was not available" in res.issues[0].text
        assert res.issues[0].severity == "critical"

    def test_real_parser_enum_formatting_in_incomplete_tasks(self, tmp_path):
        """
        Verify that _incomplete_task_items outputs lowercase strings like "[in_progress]"
        rather than "[TaskStatus.IN_PROGRESS]" when running on tasks deserialized from
        dataclasses.asdict() of a real parsed TaskChecklist object.
        """
        import dataclasses

        from meridian.parser.task_parser import parse_task_checklist

        # Write a dummy task.md content
        content = """# Title
## Section 1
- [ ] Task 1: pending item
- [/] Task 2: in_progress item
- [x] Task 3: done item
"""
        task_file = tmp_path / "task.md"
        task_file.write_text(content, encoding="utf-8")

        # Parse it to get a real TaskChecklist instance
        tasks_obj = parse_task_checklist(str(task_file))

        # Convert to dict via dataclasses.asdict
        tasks_dict = dataclasses.asdict(tasks_obj)

        # Call _incomplete_task_items
        incomplete = _incomplete_task_items(tasks_dict)

        assert len(incomplete) == 2
        assert incomplete[0] == "[pending] Task 1: pending item"
        assert incomplete[1] == "[in_progress] Task 2: in_progress item"


# ---------------------------------------------------------------------------
# TestTaskNumberReferences
# ---------------------------------------------------------------------------


class TestTaskNumberReferences:
    """Unit tests for the helper function _task_number_references."""

    def test_range_through(self):
        assert _task_number_references("Tasks 4 through 7 are still in progress...") == {
            "4",
            "5",
            "6",
            "7",
        }

    def test_list_comma(self):
        assert _task_number_references("tasks 4, 5, 6, 7 remain incomplete") == {"4", "5", "6", "7"}

    def test_singular(self):
        assert _task_number_references("Task 4 has an issue") == {"4"}

    def test_no_references(self):
        assert _task_number_references("no task references here") == set()

    def test_and_separator(self):
        assert _task_number_references("Tasks 4 and 7 are incomplete") == {"4", "7"}


# ---------------------------------------------------------------------------
# TestTaskContradictionHeuristics
# ---------------------------------------------------------------------------


class TestTaskContradictionHeuristics:
    """Integration tests for the task completion contradiction deduplication heuristics."""

    def _get_payload_for_tasks_content(self, tmp_path, content: str) -> dict:
        import dataclasses

        from meridian.parser.task_parser import parse_task_checklist

        task_file = tmp_path / "task.md"
        task_file.write_text(content, encoding="utf-8")
        tasks_obj = parse_task_checklist(str(task_file))
        return {"tasks": dataclasses.asdict(tasks_obj)}

    def test_repro_real_bug(self, tmp_path):
        # Integration test (a)
        content = (
            "- [x] Task 1: Environment & Config Hardening\n"
            "- [x] Task 2: Provider Abstraction Layer\n"
            "- [x] Task 3: Centralized Prompt Registry & Hashing\n"
            "- [/] Task 4: Database Schema Migrations & Backfill (alembic, models)\n"
            "- [/] Task 5: Core Extraction Pipeline Integration\n"
            "- [/] Task 6: Operations API (replay, quality & human review metrics, experiments)\n"
            "- [/] Task 7: Test Suite Updates & Validation\n"
        )
        payload = self._get_payload_for_tasks_content(tmp_path, content)
        v = Verdict(
            status="approved",
            summary="Approved.",
            issues=[
                ScoredIssue(
                    "Tasks 4 through 7 are still in progress and not complete, contradicting the walkthrough claim of full completion.",
                    "moderate",
                )
            ],
        )
        res = _apply_verdict_ceiling(v, payload)
        assert res.status == "changes_requested"
        assert len(res.issues) == 1
        assert (
            "Verdict capped at 'changes_requested': the following task checklist items were not completed:"
            in res.issues[0].text
        )
        assert res.issues[0].severity == "critical"

    def test_unrelated_issue_mentioning_task_not_filtered(self, tmp_path):
        # Integration test (b)
        content = (
            "- [x] Task 1: Environment & Config Hardening\n"
            "- [/] Task 4: Database Schema Migrations & Backfill (alembic, models)\n"
        )
        payload = self._get_payload_for_tasks_content(tmp_path, content)
        unrelated_issue = "Task 4's database migration introduces a potential SQL injection risk in the raw query construction."
        v = Verdict(
            status="approved",
            summary="Approved.",
            issues=[ScoredIssue(unrelated_issue, "critical")],
        )
        res = _apply_verdict_ceiling(v, payload)
        assert res.status == "changes_requested"
        assert len(res.issues) == 2
        assert res.issues[0].text == unrelated_issue
        assert (
            "Verdict capped at 'changes_requested': the following task checklist items were not completed:"
            in res.issues[1].text
        )
        assert res.issues[1].severity == "critical"

    def test_word_overlap_only_filtered(self, tmp_path):
        # Integration test (c)
        content = (
            "- [x] Task 1: Environment & Config Hardening\n"
            "- [/] Task 4: Database Schema Migrations & Backfill (alembic, models)\n"
            "- [/] Task 5: Core Extraction Pipeline Integration\n"
            "- [/] Task 6: Operations API (replay, quality & human review metrics, experiments)\n"
        )
        payload = self._get_payload_for_tasks_content(tmp_path, content)
        llm_issue = "The database schema migrations, extraction pipeline integration, and operations API work remain in progress and were not finished."
        v = Verdict(
            status="approved", summary="Approved.", issues=[ScoredIssue(llm_issue, "moderate")]
        )
        res = _apply_verdict_ceiling(v, payload)
        assert res.status == "changes_requested"
        assert len(res.issues) == 1
        assert (
            "Verdict capped at 'changes_requested': the following task checklist items were not completed:"
            in res.issues[0].text
        )
        assert res.issues[0].severity == "critical"

    def test_vague_issue_not_filtered(self, tmp_path):
        # Integration test (d)
        content = (
            "- [x] Task 1: Environment & Config Hardening\n"
            "- [/] Task 4: Database Schema Migrations & Backfill (alembic, models)\n"
        )
        payload = self._get_payload_for_tasks_content(tmp_path, content)
        vague_issue = "Some work seems incomplete."
        v = Verdict(
            status="approved", summary="Approved.", issues=[ScoredIssue(vague_issue, "minor")]
        )
        res = _apply_verdict_ceiling(v, payload)
        assert res.status == "changes_requested"
        assert len(res.issues) == 2
        assert res.issues[0].text == vague_issue
        assert (
            "Verdict capped at 'changes_requested': the following task checklist items were not completed:"
            in res.issues[1].text
        )
        assert res.issues[1].severity == "critical"

    def test_no_llm_issue_regression(self, tmp_path):
        # Integration test (e)
        content = (
            "- [x] Task 1: Environment & Config Hardening\n"
            "- [/] Task 4: Database Schema Migrations & Backfill (alembic, models)\n"
        )
        payload = self._get_payload_for_tasks_content(tmp_path, content)
        v = Verdict(status="approved", summary="Approved.", issues=[])
        res = _apply_verdict_ceiling(v, payload)
        assert res.status == "changes_requested"
        assert len(res.issues) == 1
        assert (
            "Verdict capped at 'changes_requested': the following task checklist items were not completed:"
            in res.issues[0].text
        )
        assert res.issues[0].severity == "critical"


# ---------------------------------------------------------------------------
# TestOverallSeverityAndValidation
# ---------------------------------------------------------------------------


class TestOverallSeverityAndValidation:
    """Tests deterministic overall severity calculation and parse validation rules."""

    def test_overall_severity_rejected(self):
        from meridian.review.llm_reviewer import _compute_overall_severity

        v = Verdict(status="rejected", summary="Fail", issues=[ScoredIssue("Sec", "minor")])
        assert _compute_overall_severity(v) == "critical"

    def test_overall_severity_critical_override(self):
        from meridian.review.llm_reviewer import _compute_overall_severity

        v = Verdict(status="approved", summary="Fine", issues=[ScoredIssue("Sec", "critical")])
        assert _compute_overall_severity(v) == "critical"

        v2 = Verdict(
            status="changes_requested", summary="Fine", issues=[ScoredIssue("Sec", "critical")]
        )
        assert _compute_overall_severity(v2) == "critical"

    def test_overall_severity_changes_requested_moderate(self):
        from meridian.review.llm_reviewer import _compute_overall_severity

        v = Verdict(
            status="changes_requested", summary="Fine", issues=[ScoredIssue("Sec", "moderate")]
        )
        assert _compute_overall_severity(v) == "moderate"

    def test_overall_severity_changes_requested_minor(self):
        from meridian.review.llm_reviewer import _compute_overall_severity

        v = Verdict(
            status="changes_requested", summary="Fine", issues=[ScoredIssue("Sec", "minor")]
        )
        assert _compute_overall_severity(v) == "minor"

    def test_overall_severity_changes_requested_fallback(self):
        from meridian.review.llm_reviewer import _compute_overall_severity

        v = Verdict(status="changes_requested", summary="Fine", issues=[])
        assert _compute_overall_severity(v) == "moderate"

    def test_overall_severity_approved_none(self):
        from meridian.review.llm_reviewer import _compute_overall_severity

        v = Verdict(status="approved", summary="Fine", issues=[])
        assert _compute_overall_severity(v) == "none"

    def test_overall_severity_approved_minor(self):
        from meridian.review.llm_reviewer import _compute_overall_severity

        v = Verdict(status="approved", summary="Fine", issues=[ScoredIssue("Style", "minor")])
        assert _compute_overall_severity(v) == "minor"

    def test_parse_verdict_validation_empty_issues(self):
        from meridian.review.llm_reviewer import _parse_verdict

        # Valid approved
        v = _parse_verdict('{"status": "approved", "summary": "Approved summary", "issues": []}')
        assert v.status == "approved"
        assert v.issues == []

        # Invalid changes_requested with no issues
        with pytest.raises(ValueError, match="requires at least one issue"):
            _parse_verdict('{"status": "changes_requested", "summary": "Err", "issues": []}')

        # Invalid rejected with no issues
        with pytest.raises(ValueError, match="requires at least one issue"):
            _parse_verdict('{"status": "rejected", "summary": "Err", "issues": []}')


class TestReviewProviderInterface:
    """Tests for the ReviewProvider factory and abstraction layer."""

    def test_get_provider_gemini(self, monkeypatch):
        monkeypatch.setenv("GEMINI_API_KEY", "AIzaSyFakeKey")
        with patch("google.genai.Client") as mock_client:
            provider = get_provider("gemini")
            assert isinstance(provider, GeminiProvider)
            assert provider.api_key == "AIzaSyFakeKey"
            assert provider.model_name == "gemini-3.1-flash-lite"
            mock_client.assert_called_once()
            options = mock_client.call_args.kwargs
            assert options["api_key"] == "AIzaSyFakeKey"
            assert options["http_options"].timeout == 30000
            assert options["http_options"].retry_options.attempts == 1

    def test_get_provider_unknown(self):
        with pytest.raises(RuntimeError) as exc_info:
            get_provider("nonexistent")
        assert "Unknown provider 'nonexistent'" in str(exc_info.value)
        assert "Currently supported: gemini" in str(exc_info.value)

    def test_get_provider_default(self, monkeypatch):
        monkeypatch.setenv("GEMINI_API_KEY", "AIzaSyFakeKey")
        monkeypatch.delenv("MERIDIAN_LLM_PROVIDER", raising=False)
        with patch("google.genai.Client"):
            provider = get_provider()
            assert isinstance(provider, GeminiProvider)

        monkeypatch.setenv("MERIDIAN_LLM_PROVIDER", "gemini")
        with patch("google.genai.Client"):
            provider2 = get_provider()
            assert isinstance(provider2, GeminiProvider)

    def test_missing_api_key_raises_runtime_error(self, monkeypatch):
        monkeypatch.delenv("GEMINI_API_KEY", raising=False)
        with patch("google.genai.Client") as mock_client:
            with pytest.raises(
                RuntimeError, match="GEMINI_API_KEY environment variable is not set"
            ):
                get_provider("gemini")
            mock_client.assert_not_called()

    def test_review_uses_injected_provider(self):
        class FakeProvider(ReviewProvider):
            api_key_env_var = "FAKE_API_KEY"

            @property
            def model_name(self) -> str:
                return "fake-model"

            def call_llm(self, user_message: str) -> str:
                return (
                    '{"status": "approved", "summary": "Approved by fake provider", "issues": []}'
                )

        fake_provider = FakeProvider(api_key="fake")
        payload = {}
        result = review(payload, provider=fake_provider)
        assert result.status == "approved"
        assert result.summary == "Approved by fake provider"

    def test_shared_correctness_logic_runs_with_injected_provider(self):
        class FakeProvider(ReviewProvider):
            api_key_env_var = "FAKE_API_KEY"

            @property
            def model_name(self) -> str:
                return "fake-model"

            def call_llm(self, user_message: str) -> str:
                return (
                    '{"status": "approved", "summary": "Approved by fake provider", "issues": []}'
                )

        fake_provider = FakeProvider(api_key="fake")
        payload = {"missing_artifacts": ["implementation_plan.md"]}
        result = review(payload, provider=fake_provider)
        assert result.status == "changes_requested"
        assert result.overall_severity == "critical"
