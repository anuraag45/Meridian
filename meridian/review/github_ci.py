"""Optional read-only GitHub Actions CI provenance adapter (stdlib only).

Security & honesty invariants:
- Read-only HTTP GET only; never triggers workflows or writes to GitHub.
- Uses least-privilege token from GITHUB_TOKEN (optional; works anonymously for public repos).
- Ordinary API metadata is NOT cryptographic attestation (authenticated=True means
  retrieved directly from api.github.com over HTTPS, NOT signed provenance / SLSA).
- A succeeding workflow NEVER proves that an arbitrary specific command ran; it only
  reports workflow conclusion for a commit SHA.
- Stale results and commit mismatches are explicitly flagged.
"""

from __future__ import annotations

import dataclasses
import json
import os
import re
import urllib.error
import urllib.request
from datetime import datetime, timezone

from meridian.review.provenance import ProvenanceRecord

_REPO_RE = re.compile(r"^[A-Za-z0-9_.-]+/[A-Za-z0-9_.-]+$")
_SHA_RE = re.compile(r"^[0-9a-fA-F]{7,40}$")
DEFAULT_MAX_AGE_HOURS = 24.0


class GitHubCIError(Exception):
    """Typed error for GitHub Actions API retrieval failures."""

    def __init__(self, kind: str, message: str, status_code: int | None = None):
        super().__init__(message)
        self.kind = kind  # permission | rate_limit | network | invalid | not_found
        self.message = message
        self.status_code = status_code


@dataclasses.dataclass
class GitHubWorkflowObservation:
    """Read-only observation of one GitHub Actions workflow run."""

    repository: str
    commit_sha: str
    expected_commit_sha: str
    workflow_name: str
    run_id: int
    status: str  # queued | in_progress | completed
    conclusion: str | None  # success | failure | cancelled | skipped | timed_out | ...
    html_url: str
    run_started_at: str
    updated_at: str
    retrieved_at: str
    commit_matches: bool
    is_stale: bool
    age_hours: float | None
    provenance: ProvenanceRecord


def _parse_iso(ts: str) -> datetime | None:
    if not ts:
        return None
    try:
        parsed = datetime.fromisoformat(ts.replace("Z", "+00:00"))
    except ValueError:
        return None
    # A timestamp without an offset would make datetime subtraction raise; treat it as UTC.
    return parsed if parsed.tzinfo else parsed.replace(tzinfo=timezone.utc)


def _default_urlopen(req: urllib.request.Request, timeout: float = 10.0):
    return urllib.request.urlopen(req, timeout=timeout)


def fetch_workflow_observations(
    repository: str,
    commit_sha: str,
    *,
    token: str | None = None,
    max_age_hours: float = DEFAULT_MAX_AGE_HOURS,
    now: datetime | None = None,
    urlopen=_default_urlopen,
) -> list[GitHubWorkflowObservation]:
    """Fetch read-only GitHub Actions workflow runs for *repository* and *commit_sha*.

    Never infers specific command execution from workflow conclusion.
    """
    if not _REPO_RE.match(repository):
        raise GitHubCIError("invalid", f"Invalid repository identifier: {repository!r}")
    if not _SHA_RE.match(commit_sha):
        raise GitHubCIError("invalid", f"Invalid commit SHA: {commit_sha!r}")

    url = (
        f"https://api.github.com/repos/{repository}/actions/runs?head_sha={commit_sha}&per_page=20"
    )
    headers = {
        "Accept": "application/vnd.github+json",
        "X-GitHub-Api-Version": "2022-11-28",
        "User-Agent": "Meridian-Review/3.0",
    }
    tok = token if token is not None else os.getenv("GITHUB_TOKEN", "")
    if tok:
        headers["Authorization"] = f"Bearer {tok}"

    req = urllib.request.Request(url, headers=headers, method="GET")
    try:
        with urlopen(req, timeout=10.0) as resp:
            raw = resp.read(2 * 1024 * 1024)
    except urllib.error.HTTPError as exc:
        code = getattr(exc, "code", None)
        remaining = (
            exc.headers.get("X-RateLimit-Remaining") if getattr(exc, "headers", None) else None
        )
        if code == 403 and remaining == "0":
            raise GitHubCIError(
                "rate_limit",
                "GitHub API rate limit exceeded. Set a read-only GITHUB_TOKEN or retry later.",
                code,
            ) from None
        if code == 429:
            raise GitHubCIError(
                "rate_limit", "GitHub API rate limit exceeded (HTTP 429). Retry later.", code
            ) from None
        if code in (401, 403):
            raise GitHubCIError(
                "permission",
                f"GitHub API denied access (HTTP {code}). Provide a read-only token with actions:read scope.",
                code,
            ) from None
        if code == 404:
            raise GitHubCIError(
                "not_found",
                f"Repository or workflow runs not found for {repository} (HTTP 404).",
                code,
            ) from None
        raise GitHubCIError("network", f"GitHub API returned HTTP {code}.", code) from None
    except (urllib.error.URLError, TimeoutError, OSError) as exc:
        raise GitHubCIError("network", f"GitHub API unreachable: {type(exc).__name__}.") from None

    try:
        data = json.loads(raw.decode("utf-8"))
    except (UnicodeDecodeError, json.JSONDecodeError) as exc:
        raise GitHubCIError("invalid", f"Malformed GitHub API response: {exc}") from None

    runs = data.get("workflow_runs") if isinstance(data, dict) else None
    if not isinstance(runs, list):
        raise GitHubCIError("invalid", "GitHub API response missing 'workflow_runs' array.")

    ref_now = now or datetime.now(timezone.utc)
    retrieved_at = ref_now.isoformat()
    observations: list[GitHubWorkflowObservation] = []

    for run in runs:
        if not isinstance(run, dict):
            continue
        run_sha = str(run.get("head_sha") or "")
        commit_matches = bool(
            run_sha
            and (
                run_sha.lower() == commit_sha.lower()
                or run_sha.lower().startswith(commit_sha.lower())
            )
        )
        updated_at = str(run.get("updated_at") or "")
        dt = _parse_iso(updated_at)
        age_hours = round((ref_now - dt).total_seconds() / 3600.0, 2) if dt else None
        is_stale = bool(age_hours is not None and age_hours > max_age_hours)
        conclusion = run.get("conclusion")
        status = str(run.get("status") or "unknown")
        wf_name = str(run.get("name") or "workflow")
        try:
            run_id = int(run.get("id") or 0)
        except (TypeError, ValueError):
            run_id = 0
        html_url = str(run.get("html_url") or "")

        prov = ProvenanceRecord(
            source_type="authenticated_ci",
            source_name=f"{repository}:{wf_name}#{run_id}",
            source_uri=html_url,
            commit_sha=run_sha,
            timestamp=updated_at or retrieved_at,
            sha256="",
            authenticated=True,
            execution_verified=False,  # API metadata != cryptographic attestation of individual commands
            notes=(
                "Retrieved from GitHub Actions REST API (not cryptographic attestation). "
                "Workflow conclusion does not prove a specific planned command ran."
                + (" COMMIT MISMATCH." if not commit_matches else "")
                + (" STALE OBSERVATION." if is_stale else "")
            ),
            summary={
                "repository": repository,
                "workflow_name": wf_name,
                "run_id": run_id,
                "status": status,
                "conclusion": conclusion,
                "commit_matches": commit_matches,
                "is_stale": is_stale,
                "age_hours": age_hours,
                "retrieved_at": retrieved_at,
            },
        )
        observations.append(
            GitHubWorkflowObservation(
                repository=repository,
                commit_sha=run_sha,
                expected_commit_sha=commit_sha,
                workflow_name=wf_name,
                run_id=run_id,
                status=status,
                conclusion=conclusion,
                html_url=html_url,
                run_started_at=str(run.get("run_started_at") or ""),
                updated_at=updated_at,
                retrieved_at=retrieved_at,
                commit_matches=commit_matches,
                is_stale=is_stale,
                age_hours=age_hours,
                provenance=prov,
            )
        )
    return observations


def summarize_ci_observations(observations: list[GitHubWorkflowObservation]) -> dict:
    """Summarize CI observations conservatively without claiming command-level proof."""
    if not observations:
        return {"status": "none", "warnings": ["No GitHub Actions runs found for commit."]}
    warnings: list[str] = []
    has_mismatch = any(not o.commit_matches for o in observations)
    has_failure = any(
        o.conclusion in ("failure", "timed_out", "action_required") for o in observations
    )
    has_cancelled = any(o.conclusion == "cancelled" for o in observations)
    has_stale = any(o.is_stale for o in observations)
    if has_mismatch:
        warnings.append("One or more workflow runs reference a different commit SHA.")
    if has_failure:
        warnings.append("One or more workflow runs failed or timed out.")
    if has_cancelled:
        warnings.append("One or more workflow runs were cancelled.")
    if has_stale:
        warnings.append("One or more workflow observations are stale.")
    overall = (
        "mismatch"
        if has_mismatch
        else "failed"
        if has_failure
        else "cancelled"
        if has_cancelled
        else "stale"
        if has_stale
        else "passed"
    )
    return {
        "status": overall,
        "count": len(observations),
        "warnings": warnings,
        "cryptographically_attested": False,
    }
