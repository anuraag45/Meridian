"""Logic behind the Meridian GitHub Action (see action.yml at the repository root).

All inputs arrive through environment variables, never through command-line
interpolation, so untrusted workflow or event data cannot reach a shell.

Subcommands:
    run      Review the artifacts, write the markdown comment body, step summary and outputs.
    comment  Create or update the single sticky pull request comment.

Honesty invariant: a text review never verifies execution. Every comment says so.
"""

from __future__ import annotations

import json
import os
import re
import subprocess
import sys
import urllib.error
import urllib.request
from pathlib import Path

from meridian.report import build, render
from meridian.review.inspection import NAMES, scan
from meridian.review.provenance import import_junit_xml

MARKER = "<!-- meridian-review:sticky -->"
MAX_COMMENT_CHARS = 65536
_TRUNCATION_NOTICE = "\n\n_Output truncated to fit GitHub's comment size limit._\n"
FAIL_ON_CHOICES = ("none", "minor", "moderate", "critical", "not-approved")
_SEVERITY_RANK = {"none": 0, "minor": 1, "moderate": 2, "critical": 3}
_VERDICT_LABELS = {
    "REVIEW_REQUIRED": "Review required",
    "APPROVED": "Approved by model review",
    "CHANGES_REQUESTED": "Changes requested",
    "REJECTED": "Rejected",
}
_SECRET_ENV_NAMES = ("GEMINI_API_KEY", "MERIDIAN_API_KEY", "GITHUB_TOKEN", "GH_TOKEN")
_SECRET_PATTERNS = (
    re.compile(r"AIza[0-9A-Za-z_-]{20,}"),
    re.compile(r"\bgh[pousr]_[0-9A-Za-z]{20,}"),
    re.compile(r"\bgithub_pat_[0-9A-Za-z_]{20,}"),
    # Gemini keys issued as "<2 letters>.<long token>" (prefix omitted here so the repo stays key-free).
    re.compile(r"\b[A-Z]{2}\.[0-9A-Za-z_-]{30,}"),
    re.compile(r"(?i)\b(api[_-]?key|token|secret|password)(\s*[:=]\s*)[^\s'\"]{6,}"),
)
_REPO_RE = re.compile(r"^[A-Za-z0-9_.-]+/[A-Za-z0-9_.-]+$")
_MENTION_RE = re.compile(r"@(?=[A-Za-z0-9_])")
_ISSUE_RE = re.compile(r"#(?=[0-9])")
_AUTOLINK_RE = re.compile(r"(?i)\b(https?)(?=://)|\b(www)(?=\.)")
_SKIP_DIRS = frozenset({".git", "node_modules", ".venv", "venv", "__pycache__"})


# ---------------------------------------------------------------------------
# Pure helpers (unit tested)
# ---------------------------------------------------------------------------


def redact(text: str, env: dict[str, str] | None = None) -> str:
    """Remove known secret values and secret-looking tokens from *text*."""
    source = os.environ if env is None else env
    for name in _SECRET_ENV_NAMES:
        value = source.get(name, "")
        if len(value) >= 8:
            text = text.replace(value, "[REDACTED]")
    for pattern in _SECRET_PATTERNS:
        if pattern.groups >= 2:
            text = pattern.sub(lambda m: f"{m.group(1)}{m.group(2)}[REDACTED]", text)
        else:
            text = pattern.sub("[REDACTED]", text)
    return text


def neutralize_mentions(text: str) -> str:
    """Put a zero-width space after every @ that starts a handle so GitHub does not notify anyone."""
    return _MENTION_RE.sub("@\u200b", text)


def neutralize_comment_links(text: str) -> str:
    """Break issue references and URL autolinks in artifact-derived text."""
    text = _ISSUE_RE.sub("#\u200b", neutralize_mentions(text))
    return _AUTOLINK_RE.sub(lambda match: match[0] + "\u200b", text)


def normalize_verdict(raw: object) -> str:
    """Map any verdict string onto a safe uppercase token (letters and underscores)."""
    token = re.sub(r"[^A-Z_]", "", str(raw or "").upper().replace("-", "_").replace(" ", "_"))
    return token or "REVIEW_REQUIRED"


def should_fail(fail_on: str, verdict: str, severity: str) -> bool:
    """Decide whether the action should fail for the configured threshold."""
    if fail_on == "none":
        return False
    if fail_on == "not-approved":
        return verdict != "APPROVED"
    threshold = _SEVERITY_RANK[fail_on]
    return _SEVERITY_RANK.get(str(severity).lower(), 0) >= threshold


def truncate(body: str, limit: int = MAX_COMMENT_CHARS) -> str:
    """Cut *body* to *limit* characters, keeping the marker (first line) intact."""
    if len(body) <= limit:
        return body
    keep = limit - len(_TRUNCATION_NOTICE)
    return body[:keep] + _TRUNCATION_NOTICE


def build_comment(data: dict, full_markdown: str = "", env: dict[str, str] | None = None) -> str:
    """Build the sticky PR comment body from report data. Always redacted and size-bounded."""
    verdict = normalize_verdict(data.get("verdict"))
    label = _VERDICT_LABELS.get(verdict, verdict.replace("_", " ").title())
    lines = [
        MARKER,
        f"## Meridian review: {label}",
        "",
        f"**Conversation:** `{data.get('conversation_id', '')}`  ",
        f"**Severity:** {data.get('severity', 'none')}  ",
        f"**Execution verified:** {'true' if data.get('execution_verified') else 'false'}",
        "",
        str(data.get("summary", "")),
        "",
    ]
    issues = [i for i in data.get("issues", []) if i.get("severity") in ("critical", "moderate")]
    if issues:
        lines.append("### Blocking issues")
        for item in issues:
            ref = f" ({item.get('source', '')} {item.get('reference', '')})".replace("  ", " ")
            lines.append(
                f"- **{str(item.get('severity', '')).upper()}** {item.get('text', '')}{ref}"
            )
        lines.append("")
    if full_markdown:
        lines += [
            "<details><summary>Full report</summary>",
            "",
            full_markdown,
            "",
            "</details>",
            "",
        ]
    lines.append(
        f"> {data.get('limitations') or 'Text cannot verify execution or implementation.'} "
        "A text review never proves the tests were run."
    )
    return truncate(neutralize_comment_links(redact("\n".join(lines), env)))


def resolve_in_workspace(raw: str, workspace: Path) -> Path:
    """Resolve *raw* against *workspace* and reject anything that escapes it (absolute, ``..``, symlinks)."""
    root = workspace.resolve()
    candidate = (root / raw).resolve()
    if candidate != root and root not in candidate.parents:
        raise ValueError(f"path escapes the workspace: {raw}")
    return candidate


def discover(path: str, root: Path | None = None) -> Path:
    """Return the artifact directory: *path* if given, else the first folder holding a plan file.

    *path* must stay inside *root* (the workspace, default the current directory).
    """
    base = (root or Path.cwd()).resolve()
    if path.strip():
        candidate = resolve_in_workspace(path, base)
        if not candidate.is_dir():
            raise FileNotFoundError(f"path is not a directory: {path}")
        return candidate
    found: list[Path] = []
    for dirpath, dirnames, filenames in os.walk(base):
        dirnames[:] = sorted(d for d in dirnames if d not in _SKIP_DIRS)
        if any(name in filenames for name in NAMES):
            found.append(Path(dirpath))
    if not found:
        raise FileNotFoundError(
            "no directory containing implementation_plan.md, task.md or walkthrough.md found"
        )
    return found[0].resolve()


def pr_number_from_event(event: dict, repository: str) -> int | None:
    """Return the PR number, or None for non-PR events and fork PRs (read-only token)."""
    pr = event.get("pull_request")
    if not isinstance(pr, dict) or not isinstance(pr.get("number"), int):
        return None
    head_repo = (pr.get("head") or {}).get("repo") or {}
    if head_repo.get("full_name") != repository:
        return None
    return int(pr["number"])


# ---------------------------------------------------------------------------
# Review execution
# ---------------------------------------------------------------------------


def _offline_review(folder: Path, junit: list[Path]) -> tuple[dict, str, int]:
    reports = tuple(import_junit_xml(p) for p in junit)
    report = build(scan(folder, junit_reports=reports))
    # Exit 1 mirrors `python -m meridian.offline`: offline inspection never approves.
    return report.data(), render(report, "markdown"), 1


def _llm_review(folder: Path, env: dict[str, str]) -> tuple[dict, str, int]:
    cmd = [
        sys.executable, "-m", "meridian.cli", "review",
        "--base-dir", str(folder.parent), "--conversation-id", folder.name,
        "--format", "json", "--no-loop",
    ]  # fmt: skip
    proc = subprocess.run(cmd, capture_output=True, text=True, env=env, check=False)  # noqa: S603
    try:
        data = json.loads(proc.stdout)
    except json.JSONDecodeError:
        data = {}
    if not isinstance(data, dict) or not data:
        raise RuntimeError(f"model review produced no report (exit {proc.returncode})")
    return data, "", proc.returncode


def _write_output(name: str, value: str) -> None:
    target = os.environ.get("GITHUB_OUTPUT")
    if not target or "\n" in value or "\r" in value:
        return
    with open(target, "a", encoding="utf-8") as handle:
        handle.write(f"{name}={value}\n")


def cmd_run(env: dict[str, str] | None = None) -> int:
    env = dict(os.environ if env is None else env)
    fail_on = env.get("MERIDIAN_FAIL_ON", "none").strip() or "none"
    if fail_on not in FAIL_ON_CHOICES:
        print(f"::error::fail-on must be one of {', '.join(FAIL_ON_CHOICES)}", file=sys.stderr)
        return 2
    out_dir = Path(env.get("MERIDIAN_OUT_DIR") or env.get("RUNNER_TEMP") or ".").resolve()
    workspace = Path(env.get("GITHUB_WORKSPACE") or Path.cwd()).resolve()
    try:
        folder = discover(env.get("MERIDIAN_PATH", ""), workspace)
        junit = [
            resolve_in_workspace(p, workspace) for p in env.get("MERIDIAN_JUNIT", "").split() if p
        ]
    except (FileNotFoundError, ValueError) as exc:
        print(f"::error::{redact(str(exc), env)}", file=sys.stderr)
        return 2
    use_llm = bool(env.get("GEMINI_API_KEY", "").strip())
    try:
        data, full_md, tool_exit = (
            _llm_review(folder, env) if use_llm else _offline_review(folder, junit)
        )
    except (RuntimeError, OSError, ValueError) as exc:
        print(f"::error::Meridian review failed: {redact(str(exc), env)}", file=sys.stderr)
        return 2
    data["execution_verified"] = False  # text reviews never verify execution
    verdict = normalize_verdict(data.get("verdict"))
    severity = str(data.get("severity", "none")).lower()
    body = build_comment(data, full_md, env)
    comment_path = out_dir / "meridian-comment.md"
    comment_path.write_text(body, encoding="utf-8")
    summary = env.get("GITHUB_STEP_SUMMARY")
    if summary:
        with open(summary, "a", encoding="utf-8") as handle:
            handle.write(body.replace(MARKER + "\n", "", 1) + "\n")
    failing = tool_exit == 2 or should_fail(fail_on, verdict, severity)
    for name, value in (
        ("verdict", verdict),
        ("exit-code", str(tool_exit)),
        ("report-path", str(comment_path)),
        ("should-fail", "true" if failing else "false"),
    ):
        _write_output(name, value)
    print(
        f"Meridian verdict: {verdict} (severity {severity}, tool exit {tool_exit}, mode {'llm' if use_llm else 'offline'})"
    )
    return 0


# ---------------------------------------------------------------------------
# Sticky comment
# ---------------------------------------------------------------------------


def _api(method: str, url: str, token: str, payload: dict | None = None):
    data = json.dumps(payload).encode() if payload is not None else None
    req = urllib.request.Request(url, data=data, method=method)  # noqa: S310 (https enforced by caller)
    req.add_header("Authorization", f"Bearer {token}")
    req.add_header("Accept", "application/vnd.github+json")
    req.add_header("X-GitHub-Api-Version", "2022-11-28")
    if data is not None:
        req.add_header("Content-Type", "application/json")
    with urllib.request.urlopen(req, timeout=20) as resp:  # noqa: S310
        raw = resp.read()
    return json.loads(raw) if raw else None


def cmd_comment(env: dict[str, str] | None = None, api=_api) -> int:
    env = dict(os.environ if env is None else env)
    token = env.get("GITHUB_TOKEN", "")
    repo = env.get("GITHUB_REPOSITORY", "")
    api_url = env.get("GITHUB_API_URL", "https://api.github.com").rstrip("/")
    if not token or not _REPO_RE.match(repo) or not api_url.startswith("https://"):
        print("::notice::Skipping PR comment: missing token, repository or https API URL.")
        return 0
    try:
        event = json.loads(Path(env.get("GITHUB_EVENT_PATH", "")).read_text(encoding="utf-8"))
        body = Path(env["MERIDIAN_COMMENT_FILE"]).read_text(encoding="utf-8")
    except (OSError, ValueError, KeyError):
        print("::notice::Skipping PR comment: event payload or comment file unavailable.")
        return 0
    number = pr_number_from_event(event, repo)
    if number is None:
        print(
            "::notice::Skipping PR comment: not a same-repository pull request (fork PRs have a read-only token)."
        )
        return 0
    body = truncate(neutralize_comment_links(redact(body, env)))
    base = f"{api_url}/repos/{repo}/issues"
    try:
        existing = None
        for page in range(1, 11):
            items = api("GET", f"{base}/{number}/comments?per_page=100&page={page}", token)
            for item in items or []:
                if (item.get("user") or {}).get("type") == "Bot" and str(
                    item.get("body", "")
                ).startswith(MARKER):
                    existing = item["id"]
            if existing or not items or len(items) < 100:
                break
        if existing:
            api("PATCH", f"{base}/comments/{existing}", token, {"body": body})
        else:
            api("POST", f"{base}/{number}/comments", token, {"body": body})
    except urllib.error.HTTPError as exc:
        print(
            f"::warning::Could not post PR comment (HTTP {exc.code}); the step summary still has the report."
        )
        return 0
    except (urllib.error.URLError, OSError, ValueError):
        print("::warning::Could not reach the GitHub API to post the PR comment.")
        return 0
    print("Posted Meridian PR comment.")
    return 0


def main(argv: list[str] | None = None) -> int:
    args = sys.argv[1:] if argv is None else argv
    if len(args) != 1 or args[0] not in ("run", "comment"):
        print("usage: python -m meridian.action {run|comment}", file=sys.stderr)
        return 2
    return cmd_run() if args[0] == "run" else cmd_comment()


if __name__ == "__main__":
    sys.exit(main())
