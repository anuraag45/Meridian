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
from meridian.review.llm_reviewer import (
    MODEL_NAME,
    Verdict,
    _build_user_message,
    _parse_verdict,
    _render_evidence_check,
    _apply_verdict_ceiling,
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
    issues: list[str] | None = None,
) -> str:
    return json.dumps(
        {"status": status, "summary": summary, "issues": issues or []}
    )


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
        assert "auth.py" in result.issues[0]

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
        good = _make_api_response(_valid_verdict_json("rejected", "After retry.", []))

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
        body = {"error": {"message": "Resource exhausted", "code": 429, "status": "RESOURCE_EXHAUSTED"}}
        err = APIError(code=429, response_json=body)

        good = _make_api_response(_valid_verdict_json("approved", "Succeeded on retry.", []))

        mock_client = MagicMock()
        mock_client.models.generate_content.side_effect = [err, good]

        with patch("meridian.review.llm_reviewer.genai.Client", return_value=mock_client):
            result = review({})

        assert result.status == "approved"
        assert result.summary == "Succeeded on retry."
        assert mock_client.models.generate_content.call_count == 2

    def test_api_error_on_both_calls_raises_runtime_error(self, env):
        """Both calls raise APIError — review() raises RuntimeError with details."""
        body = {"error": {"message": "Resource exhausted", "code": 429, "status": "RESOURCE_EXHAUSTED"}}
        err = APIError(code=429, response_json=body)

        mock_client = MagicMock()
        mock_client.models.generate_content.side_effect = [err, err]

        with patch("meridian.review.llm_reviewer.genai.Client", return_value=mock_client):
            with pytest.raises(RuntimeError) as exc_info:
                review({})

        assert "APIError" in str(exc_info.value)
        assert "RESOURCE_EXHAUSTED" in str(exc_info.value)
        assert "Resource exhausted" in str(exc_info.value)
        assert mock_client.models.generate_content.call_count == 2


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
            json.dumps({
                "status": "changes_requested",
                "summary": "Some issues.",
                "issues": ["Issue A", "Issue B"],
            })
        )
        assert len(v.issues) == 2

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
            _parse_verdict(
                json.dumps({"status": "uncertain", "summary": "x", "issues": []})
            )

    def test_issues_not_list_raises_value_error(self):
        with pytest.raises(ValueError, match="issues"):
            _parse_verdict(
                json.dumps({"status": "approved", "summary": "x", "issues": "oops"})
            )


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
    The VERIFIED EVIDENCE CHECK block is rendered in _build_user_message and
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
        result = _render_evidence_check(
            [{"command": "pytest tests/ -v", "demonstrated": True}]
        )
        assert "✅" in result
        assert "pytest tests/ -v" in result

    def test_render_not_demonstrated_shows_x(self):
        result = _render_evidence_check(
            [{"command": "black --check app/", "demonstrated": False}]
        )
        assert "❌" in result
        assert "black --check app/" in result
        assert "NOT FOUND" in result

    def test_render_header_present(self):
        result = _render_evidence_check(
            [{"command": "ruff check .", "demonstrated": False}]
        )
        assert "VERIFIED EVIDENCE CHECK" in result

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
        assert result.count("✅") == 1
        assert result.count("❌") == 2

    # --- integration with _build_user_message ---

    def test_evidence_check_block_appears_in_message(self):
        payload = self._payload_with_evidence(
            [{"command": "pytest tests/ -v", "demonstrated": True}]
        )
        msg = _build_user_message(payload)
        assert "VERIFIED EVIDENCE CHECK" in msg
        assert "pytest tests/ -v" in msg

    def test_evidence_check_before_json_block(self):
        payload = self._payload_with_evidence(
            [{"command": "pytest tests/ -v", "demonstrated": True}]
        )
        msg = _build_user_message(payload)
        check_pos = msg.index("VERIFIED EVIDENCE CHECK")
        json_pos = msg.index("```json")
        assert check_pos < json_pos

    def test_evidence_check_before_missing_artifacts_warning(self):
        """VERIFIED EVIDENCE CHECK must precede the ⚠️ MISSING ARTIFACTS warning."""
        payload = self._payload_with_evidence(
            [{"command": "mypy .", "demonstrated": False}],
            missing=["walkthrough.md"],
        )
        msg = _build_user_message(payload)
        check_pos = msg.index("VERIFIED EVIDENCE CHECK")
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
        assert "✅" in msg

    def test_not_demonstrated_renders_x_in_full_message(self):
        payload = self._payload_with_evidence(
            [{"command": "black --check app/", "demonstrated": False}]
        )
        msg = _build_user_message(payload)
        assert "❌" in msg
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
        assert "implementation_plan.md was not available" in capped.issues[0]
        assert "task.md" not in capped.issues[0]

    def test_verdict_capped_when_task_missing(self):
        v = Verdict(status="approved", summary="Solid changes.", issues=[])
        payload = {"missing_artifacts": ["task.md"]}
        capped = _apply_verdict_ceiling(v, payload)
        assert capped.status == "changes_requested"
        assert len(capped.issues) == 1
        assert "task.md was not available" in capped.issues[0]
        assert "implementation_plan.md" not in capped.issues[0]

    def test_verdict_capped_when_both_missing(self):
        v = Verdict(status="approved", summary="Solid.", issues=[])
        payload = {"missing_artifacts": ["implementation_plan.md", "task.md"]}
        capped = _apply_verdict_ceiling(v, payload)
        assert capped.status == "changes_requested"
        assert len(capped.issues) == 1
        assert "implementation_plan.md and task.md were not available" in capped.issues[0]

    def test_verdict_not_modified_when_already_changes_requested_or_rejected(self):
        # changes_requested
        v1 = Verdict(status="changes_requested", summary="Plan violation.", issues=["Old issue"])
        payload = {"missing_artifacts": ["implementation_plan.md"]}
        res1 = _apply_verdict_ceiling(v1, payload)
        assert res1.status == "changes_requested"
        assert res1.issues == ["Old issue"]

        # rejected
        v2 = Verdict(status="rejected", summary="Security risk.", issues=["Malware"])
        res2 = _apply_verdict_ceiling(v2, payload)
        assert res2.status == "rejected"
        assert res2.issues == ["Malware"]

    def test_verdict_not_modified_when_nothing_is_missing(self):
        v = Verdict(status="approved", summary="Perfect.", issues=[])
        payload = {"missing_artifacts": []}
        capped = _apply_verdict_ceiling(v, payload)
        assert capped.status == "approved"
        assert capped.issues == []

    def test_existing_issues_preserved_when_capped(self):
        v = Verdict(status="approved", summary="Almost perfect.", issues=["Warning: undocumented func."])
        payload = {"missing_artifacts": ["task.md"]}
        capped = _apply_verdict_ceiling(v, payload)
        assert capped.status == "changes_requested"
        assert len(capped.issues) == 2
        assert capped.issues[0] == "Warning: undocumented func."
        assert "task.md was not available" in capped.issues[1]

