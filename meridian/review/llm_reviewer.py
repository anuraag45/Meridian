"""
meridian/review/llm_reviewer.py
---------------------------------
Send a :class:`~meridian.review.context_builder.ReviewContext` payload to
Google's Gemini API and get back a structured :class:`Verdict`.

This is the first module in the project that makes real network calls.

Public API
----------
- :class:`Verdict`    — structured LLM review result.
- :func:`review`      — send payload, return :class:`Verdict`.
- ``MODEL_NAME``      — module-level constant; change to swap models.

Environment
-----------
``GEMINI_API_KEY`` must be set in the environment.  If it is missing, a clear
:class:`RuntimeError` is raised **before** any SDK object is constructed so
the error message is immediately actionable.

Structured output
-----------------
The Gemini client is called with a structured ``response_schema`` using the
Pydantic class ``VerdictSchema``.  This constrains the model to emit only valid
JSON matching the Verdict schema.

SDK and Model Choices
---------------------
- SDK: ``google-genai`` is used (imported as ``from google import genai``).
  Google's older ``google-generativeai`` SDK is deprecated and generates
  FutureWarnings urging developers to switch to ``google-genai``.
- Model: ``gemini-3.1-flash-lite`` (or ``gemini-1.5-flash``) is chosen because it
  is highly performant, has a generous free tier (no credit card billing
  setup required), and supports structured JSON outputs.

Retry logic
-----------
If the response cannot be parsed into a valid :class:`Verdict` (missing field,
wrong type, invalid ``status`` value), or if an APIError is encountered, the
API call is retried **exactly once** with identical inputs.  If the second
attempt also fails, a :class:`RuntimeError` is raised describing the failure
rather than returning a fabricated default.
"""

from __future__ import annotations

import dataclasses
import json
import os
import re
from typing import Literal

from abc import ABC, abstractmethod
from google import genai
from google.genai import types
from google.genai.errors import APIError
from pydantic import BaseModel

class ProviderAPIError(Exception):
    """Common exception for provider-specific API/network failures."""

    def __init__(
        self,
        message: str,
        code: int | None = None,
        status: str | None = None,
        original_class_name: str | None = None,
    ):
        super().__init__(message)
        self.message = message
        self.code = code
        self.status = status
        self.original_class_name = original_class_name


class ReviewProvider(ABC):
    """Abstract base class for swappable LLM providers."""

    api_key_env_var: str = ""

    def __init__(self, api_key: str):
        self.api_key = api_key

    @abstractmethod
    def call_llm(self, user_message: str) -> str:
        """
        Send *user_message* to the model and return the raw JSON response text.

        Raises ValueError for malformed/empty response; raises ProviderAPIError
        for API/network failures.
        """
        pass

    @property
    @abstractmethod
    def model_name(self) -> str:
        """Return the model identifier."""
        pass


class GeminiProvider(ReviewProvider):
    """Google Gemini API provider implementation."""

    api_key_env_var = "GEMINI_API_KEY"
    MODEL_NAME = "gemini-3.1-flash-lite"

    def __init__(self, api_key: str):
        super().__init__(api_key)
        self.client = genai.Client(api_key=api_key)

    @property
    def model_name(self) -> str:
        return self.MODEL_NAME

    def call_llm(self, user_message: str) -> str:
        config = types.GenerateContentConfig(
            system_instruction=_SYSTEM_PROMPT,
            response_mime_type="application/json",
            response_schema=VerdictSchema,
        )
        try:
            response = self.client.models.generate_content(
                model=self.MODEL_NAME,
                contents=user_message,
                config=config,
            )
        except APIError as exc:
            raise ProviderAPIError(
                message=getattr(exc, "message", str(exc)),
                code=getattr(exc, "code", None),
                status=getattr(exc, "status", None),
                original_class_name=type(exc).__name__,
            ) from exc

        content = response.text
        if not content:
            raise RuntimeError("API returned an empty response content.")
        return content


def get_provider(provider_name: str | None = None) -> ReviewProvider:
    """
    Factory function to resolve and instantiate the requested ReviewProvider.
    """
    if provider_name is None:
        provider_name = os.environ.get("MERIDIAN_LLM_PROVIDER", "gemini")

    if provider_name != "gemini":
        raise RuntimeError(
            f"Unknown provider '{provider_name}'. Currently supported: gemini. "
            "(Additional providers can be added later — see MERIDIAN_STANDARDS.md.)"
        )

    provider_class = GeminiProvider
    env_var = provider_class.api_key_env_var
    api_key = os.environ.get(env_var)
    if not api_key:
        prefix = "AIzaSy..." if env_var == "GEMINI_API_KEY" else "..."
        raise RuntimeError(
            f"{env_var} environment variable is not set. "
            f"Export it before running Meridian:\n"
            f"    export {env_var}={prefix}"
        )

    return provider_class(api_key=api_key)


# Module-level constant — change here to swap models project-wide.
# We choose gemini-3.1-flash-lite as the default model because it is Google's
# modern multimodal model, supports structured outputs, and has a free tier.
#
# Model names on Gemini's API have a history of deprecation with short notice
# (see: gemini-2.5-flash retired without triggering any error until called).
# If review() starts failing with a 404 ClientError mentioning a model is
# 'no longer available', check https://ai.google.dev/gemini-api/docs/deprecations
# for the current recommended replacement before assuming it's a code bug.
#
# Switched from gemini-3.5-flash to gemini-3.1-flash-lite on 2026-07-10 due to
# persistent 503 ServerError 'high demand' responses from gemini-3.5-flash
# shortly after its GA release — flash-lite tier models generally have higher
# request capacity. If flash-lite also becomes unreliable, this project's
# multi-provider abstraction work (see MERIDIAN_STANDARDS.md priority queue
# item 6) is the intended long-term fix, not further single-model swapping.
# ---------------------------------------------------------------------------

MODEL_NAME = GeminiProvider.MODEL_NAME

# ---------------------------------------------------------------------------
# Data model & Schema
# ---------------------------------------------------------------------------

VALID_STATUSES = {"approved", "changes_requested", "rejected"}


@dataclasses.dataclass
class ScoredIssue:
    """An issue identified in the review, with an associated severity level."""

    text: str
    severity: Literal["critical", "moderate", "minor"]


@dataclasses.dataclass
class Verdict:
    """
    Structured review result produced by the LLM.

    Attributes
    ----------
    status:
        One of ``"approved"``, ``"changes_requested"``, or ``"rejected"``.
    summary:
        A concise human-readable summary of the verdict, typically 2–5
        sentences.
    issues:
        Ordered list of specific concerns or deficiencies found.  Empty list
        when ``status == "approved"`` and no issues were identified.
    overall_severity:
        Determined severity of the verdict as a whole.
    """

    status: Literal["approved", "changes_requested", "rejected"]
    summary: str
    issues: list[ScoredIssue]
    overall_severity: Literal["none", "minor", "moderate", "critical"] = "none"


class IssueSchema(BaseModel):
    """Pydantic schema for an individual issue."""

    text: str
    severity: Literal["critical", "moderate", "minor"]


class VerdictSchema(BaseModel):
    """Pydantic schema used to constrain Gemini's structured output."""

    status: Literal["approved", "changes_requested", "rejected"]
    summary: str
    issues: list[IssueSchema]


# ---------------------------------------------------------------------------
# System prompt
# ---------------------------------------------------------------------------

_SYSTEM_PROMPT = """\
You are an automated code-review gate for AI-generated software changes.

Your job is to evaluate a single Antigravity AI agent's implementation \
against its stated plan, task checklist, and the walkthrough it produced \
after completion.

━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━
CRITICAL EVIDENCE STANDARD — READ THIS BEFORE EVALUATING ANYTHING ELSE
━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━

When judging functional correctness (axis 3) and ANY claim that tests, lints, \
or type-checks passed, you MUST distinguish between two categories of evidence:

DEMONSTRATED evidence — the walkthrough shows BOTH of the following:
  (a) an actual command that was run, e.g. `pytest tests/ -v`, \
`black --check src/`, `ruff check .`, `mypy meridian/`
  (b) a concrete result, e.g. a pass/fail count ("31 passed, 0 failed"), \
a status line ("no issues found"), or explicit tool output.

DESCRIBED intent — the walkthrough only explains what a test file, directory, \
or tool is supposed to check, with no command and no result shown. \
Example: "unit/: Checks configuration loaders, hashing, token lifecycle" — \
this describes what the tests cover, NOT that they were run or passed.

Rules you MUST follow:
• Only DEMONSTRATED evidence justifies crediting a verification step as passed.
• If the plan's Verification Plan lists specific commands (e.g. \
`black --check`, `ruff check`, `mypy`, `pytest`) and the walkthrough does NOT \
show those commands actually being run with results, treat each missing command \
as an unverified gap and call it out explicitly in the "issues" array — even \
if everything else looks correct.
• Never use language like "successful linting" or "passing test suite" in your \
summary unless that specific claim has DEMONSTRATED evidence in the walkthrough.
• Do NOT let one strong piece of demonstrated evidence (e.g. a successful \
frontend type-check with real output) cause you to generalise confidence across \
separate, unverified claims (e.g. backend linting or a different test suite). \
Each verification claim must stand on its own evidence.
• Silence (no mention of a verification step in the walkthrough) is NOT \
evidence of success. Treat it the same as DESCRIBED intent — flag it.
• A VERIFIED EVIDENCE CHECK section is injected into the user message BEFORE \
the JSON payload.  It lists each command from the plan's Verification Plan and \
states definitively whether that exact command string was found in the \
walkthrough (based on literal substring matching, not your reading of the \
text).  ✔️ DEMONSTRATED means the exact command was found; ❌ NOT FOUND means \
it was not.  Treat ❌ NOT FOUND as authoritative — do not second-guess it by \
re-reading the walkthrough yourself.  These are facts, not your judgment.
• Do NOT author your own issue about implementation_plan.md or task.md being \
missing — this is handled automatically and appended to your issues list by the \
system after you respond. Focus your issues array on other concerns: functional \
correctness, security risk, cross-module impact, and specific undemonstrated \
claims. If the only problem you can find is that a required artifact is \
missing, leave issues as an empty array — the missing-artifact issue will \
still be added automatically.

━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━

Evaluate on the following axes:
1. **Plan conformance** — Does the implementation match the pre-coding \
implementation plan and change list exactly? Were promised files created or \
modified as described?
2. **Task completion** — Does the task checklist status reflect the actual \
work done? Are pending ([  ]) or in-progress ([/]) items accounted for?
3. **Functional correctness** — Given the plan's stated intent, does the \
walkthrough's evidence (test output, verification steps) support that the \
code works as intended? Apply the CRITICAL EVIDENCE STANDARD above to every \
verification claim — do not credit described intent as demonstrated outcome.
4. **Security risk** — Are there any obvious security concerns introduced \
by the described changes (e.g. exposed secrets, unsafe inputs, privilege \
escalation)?
5. **Cross-module impact** — Do the described changes risk breaking \
interconnected modules not mentioned in the plan?

Return a JSON object with exactly three fields:
- "status": one of "approved", "changes_requested", or "rejected"
- "summary": a thorough paragraph (roughly 5-10 sentences) that explains what was implemented, walks through your reasoning for each of the 5 evaluation axes where relevant, and justifies the final verdict — not just a one-line conclusion.
- "issues": an array of issue objects. Each issue has:
  • "text": a complete, specific, actionable sentence explaining WHAT the problem is and WHY it matters — not a fragment or a headline. E.g. "The walkthrough claims the auth module was tested but provides no pytest output or pass/fail count, so functional correctness for that module cannot be verified."
  • "severity": one of "critical", "moderate", "minor" based on functional impact:
    - "critical": core functionality is unverified or demonstrably broken (e.g., a required verification command from the plan was never run, a claimed feature has no evidence it works, or a major security flaw would break correct operation).
    - "moderate": a real, legitimate concern exists, but it does not undermine confidence in core functionality as a whole (e.g., a secondary/manual verification step was not demonstrated but core tests were, or a minor scope deviation occurred).
    - "minor": cosmetic, stylistic, or a low-consequence observation that doesn't affect whether the code actually works (e.g., a naming inconsistency, a minor suggestion for improvement, or a very minor undocumented detail).

Do not assign severity based on how many words you used to describe the issue, or how confident-sounding your language is — assign it based on actual functional impact as defined above. (Empty array if status is "approved" with no caveats)
"""


# ---------------------------------------------------------------------------
# Internal helpers — prompt construction
# ---------------------------------------------------------------------------

def _render_evidence_check(evidence_check: list) -> str:
    """
    Render the ``evidence_check`` list from the payload as a clearly labelled
    deterministic fact block.

    *evidence_check* is a list of dicts with ``"command"`` and
    ``"demonstrated"`` keys, as produced by
    :func:`~meridian.review.evidence_checker.check_verification_evidence` and
    serialised by :func:`~meridian.review.context_builder.to_llm_payload`.

    Returns an empty string when *evidence_check* is empty.
    """
    if not evidence_check:
        return ""

    lines: list[str] = [
        "VERIFIED EVIDENCE CHECK "
        "(deterministic, not your judgment — trust this):",
    ]
    for item in evidence_check:
        cmd = item.get("command", "")
        demonstrated = item.get("demonstrated", False)
        if demonstrated:
            lines.append(f"✅ DEMONSTRATED: {cmd}")
        else:
            lines.append(f"❌ NOT FOUND IN WALKTHROUGH: {cmd}")
    return "\n".join(lines)


def _build_user_message(payload: dict) -> str:
    """
    Construct the user message string from *payload*.

    Sections injected, in order:
    1. VERIFIED EVIDENCE CHECK — deterministic per-command fact list (when
       ``evidence_check`` is non-empty), or a clear notice when no commands
       were found in the plan.
    2. Missing-artifacts warning (only when ``missing_artifacts`` is
       non-empty).
    3. The full JSON payload.
    """
    parts: list[str] = []

    # 1. Deterministic per-command evidence check — highest authority.
    evidence_check = payload.get("evidence_check", [])
    if evidence_check:
        parts.append(_render_evidence_check(evidence_check))
    else:
        parts.append(
            "VERIFIED EVIDENCE CHECK: "
            "No specific verification commands were found in the plan to check."
        )

    # 2. Deterministic task completion check.
    incomplete_tasks = _incomplete_task_items(payload.get("tasks"))
    if incomplete_tasks:
        list_str = ", ".join(f"'{item}'" for item in incomplete_tasks)
        parts.append(
            f"TASK COMPLETION CHECK (deterministic): the following task checklist items are NOT marked done: {list_str}. "
            f"If the walkthrough describes this work as complete, that is a direct contradiction — flag it as an issue."
        )

    # 2. Missing-artifacts warning.
    missing = payload.get("missing_artifacts", [])
    if missing:
        missing_str = ", ".join(f"``{name}``" for name in missing)
        parts.append(
            f"⚠️  MISSING ARTIFACTS: {missing_str}\n"
            "The following analysis is based on incomplete evidence.\n"
        )

    # 3. Full JSON payload.
    parts.append("Below is the full conversation artifact payload in JSON:\n")
    parts.append("```json")
    parts.append(json.dumps(payload, indent=2))
    parts.append("```")

    return "\n".join(parts)


def _parse_verdict(raw_json: str) -> Verdict:
    """
    Parse *raw_json* string into a :class:`Verdict`.

    Raises :class:`ValueError` if any field is missing, has the wrong type, or
    ``status`` is not one of the three valid values — callers use this signal
    to decide whether to retry.
    """
    try:
        data = json.loads(raw_json)
    except json.JSONDecodeError as exc:
        raise ValueError(f"Response is not valid JSON: {exc}") from exc

    if not isinstance(data, dict):
        raise ValueError(f"Expected a JSON object, got {type(data).__name__}")

    # Validate required fields and types.
    for field in ("status", "summary", "issues"):
        if field not in data:
            raise ValueError(f"Response missing required field: {field!r}")

    status = data["status"]
    if not isinstance(status, str):
        raise ValueError(f"'status' must be a string, got {type(status).__name__}")
    if status not in VALID_STATUSES:
        raise ValueError(
            f"'status' must be one of {sorted(VALID_STATUSES)}, got {status!r}"
        )

    summary = data["summary"]
    if not isinstance(summary, str):
        raise ValueError(f"'summary' must be a string, got {type(summary).__name__}")

    issues = data["issues"]
    if not isinstance(issues, list):
        raise ValueError(f"'issues' must be a list, got {type(issues).__name__}")

    scored_issues = []
    for item in issues:
        if not isinstance(item, dict):
            raise ValueError(f"Each item in 'issues' must be a dict, got {type(item).__name__}")
        if "text" not in item:
            raise ValueError("Issue missing 'text' field")
        if "severity" not in item:
            raise ValueError("Issue missing 'severity' field")

        text = item["text"]
        severity = item["severity"]
        if not isinstance(text, str):
            raise ValueError(f"Issue 'text' must be a string, got {type(text).__name__}")
        if not isinstance(severity, str):
            raise ValueError(f"Issue 'severity' must be a string, got {type(severity).__name__}")
        if severity not in ("critical", "moderate", "minor"):
            raise ValueError(f"Issue 'severity' must be one of 'critical', 'moderate', 'minor', got {severity!r}")

        scored_issues.append(ScoredIssue(text=text, severity=severity))

    if status in ("changes_requested", "rejected") and not scored_issues:
        raise ValueError(f"Verdict status {status!r} requires at least one issue in 'issues'.")

    return Verdict(
        status=status,  # type: ignore[arg-type]
        summary=summary,
        issues=scored_issues,
    )


def _compute_overall_severity(verdict: Verdict) -> Literal["none", "minor", "moderate", "critical"]:
    """
    Compute the overall severity of a verdict deterministically.
    """
    if verdict.status == "rejected":
        return "critical"

    # Critical overrides
    if any(issue.severity == "critical" for issue in verdict.issues):
        return "critical"

    if verdict.status == "changes_requested":
        if any(issue.severity == "moderate" for issue in verdict.issues):
            return "moderate"
        if verdict.issues:
            # All remaining must be minor
            return "minor"
        # Fallback (changes_requested with zero issues - should be unreachable due to validation)
        return "moderate"

    # status == "approved"
    if not verdict.issues:
        return "none"
    return "minor"





_INCOMPLETENESS_KEYWORDS = frozenset({
    "in progress",
    "in_progress",
    "in-progress",
    "incomplete",
    "not complete",
    "not done",
    "not finished",
    "partially complete",
    "unfinished",
    "still pending",
    "not yet complete",
    "not yet done",
    "remaining tasks",
    "outstanding tasks",
})

_STOPWORDS = frozenset({
    "the", "a", "an", "is", "are", "was", "were", "and", "or", "but", "not",
    "this", "that", "these", "those", "of", "to", "in", "on", "for", "with",
    "as", "by", "at", "from", "be", "been", "being", "it", "its", "which",
    "while", "still", "task", "tasks", "checklist", "item", "items",
})

_TASK_NUMBER_LIST_RE = re.compile(
    r'\bTasks?\s+(\d+(?:\s*(?:,|and|through|-|to)\s*\d+)*)',
    re.IGNORECASE,
)

_RANGE_TOKEN_RE = re.compile(r'\d+|through|-|to|,|and', re.IGNORECASE)


def _significant_words(text: str) -> set[str]:
    """
    Lowercase the text, extract word tokens of length >= 4 using regex \b[a-z]{4,}\b,
    and remove stopwords.
    """
    if not text:
        return set()
    tokens = re.findall(r"\b[a-z]{4,}\b", text.lower())
    return {t for t in tokens if t not in _STOPWORDS}


def _task_number_references(text: str) -> set[str]:
    """
    Extract every task number and range of task numbers mentioned in text.
    """
    numbers: set[str] = set()
    for match in _TASK_NUMBER_LIST_RE.finditer(text):
        span_text = match.group(1)
        tokens = _RANGE_TOKEN_RE.findall(span_text)
        prev_num = None
        pending_range = False
        for token in tokens:
            if token.isdigit():
                if pending_range and prev_num is not None:
                    lo, hi = sorted([int(prev_num), int(token)])
                    for i in range(lo, hi + 1):
                        numbers.add(str(i))
                    pending_range = False
                else:
                    numbers.add(token)
                prev_num = token
            else:
                tok_lower = token.lower()
                if tok_lower in ("through", "-", "to"):
                    pending_range = True
    return numbers


def _is_duplicate_incomplete_task_issue(issue_text: str, incomplete_items: list[str]) -> bool:
    """
    Deliberately conservative heuristic to identify duplicate incomplete task issues.

    It requires an explicit incompleteness keyword as a gate (never filters an issue
    just for mentioning task numbers or overlapping words alone, e.g. a legitimate
    unrelated issue that happens to mention "Task 4" for a different reason must NOT
    be filtered), combined with either meaningful word overlap or multiple shared
    task-number references, to reduce false positives.
    """
    incomplete_words = set()
    incomplete_task_numbers = set()
    for item in incomplete_items:
        incomplete_words.update(_significant_words(item))
        incomplete_task_numbers.update(_task_number_references(item))

    issue_words = _significant_words(issue_text)
    issue_task_numbers = _task_number_references(issue_text)

    has_incompleteness_keyword = any(kw in issue_text.lower() for kw in _INCOMPLETENESS_KEYWORDS)

    overlap_count = len(issue_words & incomplete_words)
    overlap_ratio = overlap_count / max(len(issue_words), 1)

    number_overlap = len(issue_task_numbers & incomplete_task_numbers)

    is_dup = has_incompleteness_keyword and (
        overlap_ratio >= 0.25 or
        number_overlap >= 2 or
        (number_overlap >= 1 and overlap_ratio >= 0.15)
    )
    return is_dup


def _incomplete_task_items(tasks) -> list[str]:
    """
    Recursively collect all incomplete task items, accepting either a
    TaskChecklist object or its serialized dict representation.
    """
    if tasks is None:
        return []

    result: list[str] = []

    # If it's a dict (serialized representation)
    if isinstance(tasks, dict):
        def _walk_dict(items: list[dict]) -> None:
            for item in items:
                status = item.get("status")
                status_str = status.value if hasattr(status, "value") else status
                if status_str != "done":
                    result.append(f"[{status_str}] {item.get('text', '')}")
                _walk_dict(item.get("children", []))

        for section in tasks.get("sections", []):
            _walk_dict(section.get("items", []))

    else:
        # Otherwise, assume it's a TaskChecklist object (live object)
        from meridian.parser.task_parser import TaskStatus

        def _walk_obj(items: list) -> None:
            for item in items:
                status = item.status
                status_str = status.value if hasattr(status, "value") else status
                if status_str != TaskStatus.DONE:
                    result.append(f"[{status_str}] {item.text}")
                _walk_obj(item.children)

        for section in tasks.sections:
            _walk_obj(section.items)

    return result


def _apply_verdict_ceiling(verdict: Verdict, payload: dict) -> Verdict:
    """
    Apply a deterministic ceiling to the verdict status when required plan
    or task artifacts are missing, or when task checklist items are incomplete.

    If either ``implementation_plan.md`` or ``task.md`` is missing, or if there
    are incomplete task items, the verdict cannot be approved.
    """
    missing = payload.get("missing_artifacts", [])
    has_missing_plan = "implementation_plan.md" in missing
    has_missing_task = "task.md" in missing

    # Retrieve any incomplete task items
    incomplete_tasks = _incomplete_task_items(payload.get("tasks"))

    if (has_missing_plan or has_missing_task or incomplete_tasks) and verdict.status == "approved":
        filtered_issues = []
        for issue in verdict.issues:
            is_dup = False
            issue_text = issue.text
            # Check missing files duplicate
            if has_missing_plan and "implementation_plan.md" in issue_text:
                if any(w in issue_text.lower() for w in ["missing", "not provided", "not available", "absent"]):
                     is_dup = True
            if has_missing_task and "task.md" in issue_text:
                if any(w in issue_text.lower() for w in ["missing", "not provided", "not available", "absent"]):
                     is_dup = True

            # Check incomplete task items duplicate
            if not is_dup and incomplete_tasks:
                if _is_duplicate_incomplete_task_issue(issue_text, incomplete_tasks):
                    is_dup = True

            if not is_dup:
                filtered_issues.append(issue)

        new_issues = []

        # Missing plan/task warnings (critical)
        if has_missing_plan or has_missing_task:
            if has_missing_plan and has_missing_task:
                msg = (
                    "Verdict capped at 'changes_requested': implementation_plan.md and task.md "
                    "were not available, so plan conformance and task completion could not be independently verified."
                )
            elif has_missing_plan:
                msg = (
                    "Verdict capped at 'changes_requested': implementation_plan.md was not available, "
                    "so plan conformance could not be independently verified."
                )
            else:
                msg = (
                    "Verdict capped at 'changes_requested': task.md was not available, "
                    "so task completion could not be independently verified."
                )
            new_issues.append(ScoredIssue(text=msg, severity="critical"))

        # Incomplete tasks warnings (critical)
        if incomplete_tasks:
            items_str = ", ".join(f"'{item}'" for item in incomplete_tasks)
            msg = f"Verdict capped at 'changes_requested': the following task checklist items were not completed: {items_str}."
            new_issues.append(ScoredIssue(text=msg, severity="critical"))

        return Verdict(
            status="changes_requested",
            summary=verdict.summary,
            issues=filtered_issues + new_issues,
        )
    return verdict


# ---------------------------------------------------------------------------
# Public API
# ---------------------------------------------------------------------------

def review(payload: dict, provider: ReviewProvider | None = None) -> Verdict:
    """
    Send *payload* to the configured LLM provider and return a :class:`Verdict`.

    Parameters
    ----------
    payload:
        The dict produced by
        :func:`~meridian.review.context_builder.to_llm_payload`.
    provider:
        Optional :class:`ReviewProvider` dependency injection. If omitted,
        instantiates the default provider based on environment variables.

    Returns
    -------
    Verdict
        Parsed and validated review verdict from the model.

    Raises
    ------
    RuntimeError
        - If the required API key environment variable is not set.
        - If both the initial call and the single retry fail to produce a
          valid :class:`Verdict`.
    """
    if provider is None:
        provider = get_provider()

    user_message = _build_user_message(payload)

    last_error: Exception | None = None
    for attempt in range(2):  # initial + one retry
        try:
            raw = provider.call_llm(user_message)
            parsed = _parse_verdict(raw)
            final_verdict = _apply_verdict_ceiling(parsed, payload)
            final_verdict.overall_severity = _compute_overall_severity(final_verdict)
            return final_verdict
        except (ValueError, RuntimeError, ProviderAPIError) as exc:
            last_error = exc
            if attempt == 0:
                # Retry silently — the retry is intentional.
                continue

    # Extract ProviderAPIError details if possible to make the error message clear.
    last_error_details = str(last_error)
    if isinstance(last_error, ProviderAPIError):
        code = last_error.code
        status = last_error.status
        msg = last_error.message
        cls_name = last_error.original_class_name or type(last_error).__name__
        details = []
        if code is not None:
            details.append(f"code: {code}")
        if status:
            details.append(f"status: {status}")
        if msg:
            details.append(f"message: {msg}")
        if details:
            last_error_details = f"{cls_name} ({', '.join(details)})"
        else:
            last_error_details = f"{cls_name}: {last_error}"
    else:
        last_error_details = f"{type(last_error).__name__}: {last_error}"

    raise RuntimeError(
        "The LLM did not return a valid structured verdict after two attempts. "
        f"Last error: {last_error_details}"
    )
