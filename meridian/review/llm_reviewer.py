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
- Model: ``gemini-2.5-flash`` (or ``gemini-1.5-flash``) is chosen because it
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
from typing import Literal

from google import genai
from google.genai import types
from google.genai.errors import APIError
from pydantic import BaseModel

# ---------------------------------------------------------------------------
# Module-level constant — change here to swap models project-wide.
# We choose gemini-2.5-flash as the default model because it is Google's
# modern multimodal model, supports structured outputs, and has a free tier.
# ---------------------------------------------------------------------------

MODEL_NAME = "gemini-2.5-flash"

# ---------------------------------------------------------------------------
# Data model & Schema
# ---------------------------------------------------------------------------

VALID_STATUSES = {"approved", "changes_requested", "rejected"}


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
    """

    status: Literal["approved", "changes_requested", "rejected"]
    summary: str
    issues: list[str]


class VerdictSchema(BaseModel):
    """Pydantic schema used to constrain Gemini's structured output."""

    status: Literal["approved", "changes_requested", "rejected"]
    summary: str
    issues: list[str]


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
- "issues": an array of specific concerns. Each issue string must be a complete, specific, actionable sentence explaining WHAT the problem is and WHY it matters — not a fragment or a headline. E.g. Bad: "Missing tests", Good: "The walkthrough claims the auth module was tested but provides no pytest output or pass/fail count, so functional correctness for that module cannot be verified." (empty array if status is "approved" with no caveats)

Be concise and precise in your analysis. Do not invent issues that are not evidenced by the provided artifacts.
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
    if not all(isinstance(item, str) for item in issues):
        raise ValueError("All items in 'issues' must be strings")

    return Verdict(
        status=status,  # type: ignore[arg-type]
        summary=summary,
        issues=issues,
    )


def _call_api(client: genai.Client, user_message: str) -> str:
    """
    Make a single Gemini API call and return the generated raw JSON string.

    Raises :class:`RuntimeError` if the response has no content.
    """
    config = types.GenerateContentConfig(
        system_instruction=_SYSTEM_PROMPT,
        response_mime_type="application/json",
        response_schema=VerdictSchema,
    )
    response = client.models.generate_content(
        model=MODEL_NAME,
        contents=user_message,
        config=config,
    )
    content = response.text
    if not content:
        raise RuntimeError("API returned an empty response content.")
    return content


def _apply_verdict_ceiling(verdict: Verdict, payload: dict) -> Verdict:
    """
    Apply a deterministic ceiling to the verdict status when required plan
    or task artifacts are missing.

    If either ``implementation_plan.md`` or ``task.md`` is missing, the verdict
    cannot be approved.
    """
    missing = payload.get("missing_artifacts", [])
    has_missing_plan = "implementation_plan.md" in missing
    has_missing_task = "task.md" in missing

    if (has_missing_plan or has_missing_task) and verdict.status == "approved":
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
        return Verdict(
            status="changes_requested",
            summary=verdict.summary,
            issues=verdict.issues + [msg],
        )
    return verdict


# ---------------------------------------------------------------------------
# Public API
# ---------------------------------------------------------------------------

def review(payload: dict) -> Verdict:
    """
    Send *payload* to Google's Gemini API and return a :class:`Verdict`.

    Parameters
    ----------
    payload:
        The dict produced by
        :func:`~meridian.review.context_builder.to_llm_payload`.

    Returns
    -------
    Verdict
        Parsed and validated review verdict from the model.

    Raises
    ------
    RuntimeError
        - If ``GEMINI_API_KEY`` is not set in the environment.
        - If both the initial call and the single retry fail to produce a
          valid :class:`Verdict`.
    """
    api_key = os.environ.get("GEMINI_API_KEY")
    if not api_key:
        raise RuntimeError(
            "GEMINI_API_KEY environment variable is not set. "
            "Export it before running Meridian:\n"
            "    export GEMINI_API_KEY=AIzaSy..."
        )

    client = genai.Client(api_key=api_key)
    user_message = _build_user_message(payload)

    last_error: Exception | None = None
    for attempt in range(2):  # initial + one retry
        try:
            raw = _call_api(client, user_message)
            parsed = _parse_verdict(raw)
            return _apply_verdict_ceiling(parsed, payload)
        except (ValueError, RuntimeError, APIError) as exc:
            last_error = exc
            if attempt == 0:
                # Retry silently — the retry is intentional.
                continue

    # Extract APIError details if possible to make the error message clear.
    last_error_details = str(last_error)
    if isinstance(last_error, APIError):
        code = getattr(last_error, "code", None)
        status = getattr(last_error, "status", None)
        msg = getattr(last_error, "message", None)
        details = []
        if code is not None:
            details.append(f"code: {code}")
        if status:
            details.append(f"status: {status}")
        if msg:
            details.append(f"message: {msg}")
        if details:
            last_error_details = f"{type(last_error).__name__} ({', '.join(details)})"
        else:
            last_error_details = f"{type(last_error).__name__}: {last_error}"
    else:
        last_error_details = f"{type(last_error).__name__}: {last_error}"

    raise RuntimeError(
        "The LLM did not return a valid structured verdict after two attempts. "
        f"Last error: {last_error_details}"
    )
