"""Phase 3 tests: GitHub Actions provenance mocks, real-world eval, multi-framework evidence, and report fixes."""

from __future__ import annotations

import io
import json
import urllib.error
from datetime import datetime, timedelta, timezone
from pathlib import Path

import pytest

from benchmarks.real_world_eval import (
    prepare_annotation_template,
    sanitize_text,
    score_annotated_dataset,
)
from meridian.report import build, render
from meridian.review.evidence_checker import classify
from meridian.review.github_ci import (
    GitHubCIError,
    fetch_workflow_observations,
    summarize_ci_observations,
)
from meridian.review.inspection import scan
from meridian.server import DEMO_DIR


class _FakeResp:
    def __init__(self, payload: dict):
        self._raw = json.dumps(payload).encode("utf-8")

    def read(self, _n: int = -1) -> bytes:
        return self._raw

    def __enter__(self):
        return self

    def __exit__(self, *args):
        return False


def _run_payload(sha: str, conclusion: str = "success", age_hours: float = 1.0):
    now = datetime(2026, 12, 21, 12, 0, tzinfo=timezone.utc)
    updated = (now - timedelta(hours=age_hours)).isoformat().replace("+00:00", "Z")
    return now, {
        "workflow_runs": [
            {
                "id": 101,
                "name": "CI",
                "head_sha": sha,
                "status": "completed",
                "conclusion": conclusion,
                "html_url": "https://github.com/acme/repo/actions/runs/101",
                "run_started_at": updated,
                "updated_at": updated,
            }
        ]
    }


def test_github_ci_correct_commit_never_claims_command_execution():
    sha = "a" * 40
    now, payload = _run_payload(sha, "success", age_hours=0.5)
    obs = fetch_workflow_observations(
        "acme/repo", sha, now=now, urlopen=lambda req, timeout=10: _FakeResp(payload)
    )
    assert len(obs) == 1
    assert obs[0].commit_matches is True
    assert obs[0].is_stale is False
    assert obs[0].provenance.authenticated is True
    assert obs[0].provenance.execution_verified is False
    summary = summarize_ci_observations(obs)
    assert summary["status"] == "passed"
    assert summary["cryptographically_attested"] is False


def test_github_ci_incorrect_commit_failed_cancelled_stale():
    now, p_bad = _run_payload("b" * 40, "success")
    obs_bad = fetch_workflow_observations(
        "acme/repo", "a" * 40, now=now, urlopen=lambda req, timeout=10: _FakeResp(p_bad)
    )
    assert obs_bad[0].commit_matches is False
    assert summarize_ci_observations(obs_bad)["status"] == "mismatch"

    _, p_fail = _run_payload("a" * 40, "failure")
    obs_fail = fetch_workflow_observations(
        "acme/repo", "a" * 40, now=now, urlopen=lambda req, timeout=10: _FakeResp(p_fail)
    )
    assert summarize_ci_observations(obs_fail)["status"] == "failed"

    _, p_cancel = _run_payload("a" * 40, "cancelled")
    obs_cancel = fetch_workflow_observations(
        "acme/repo", "a" * 40, now=now, urlopen=lambda req, timeout=10: _FakeResp(p_cancel)
    )
    assert summarize_ci_observations(obs_cancel)["status"] == "cancelled"

    _, p_stale = _run_payload("a" * 40, "success", age_hours=72.0)
    obs_stale = fetch_workflow_observations(
        "acme/repo",
        "a" * 40,
        max_age_hours=24.0,
        now=now,
        urlopen=lambda req, timeout=10: _FakeResp(p_stale),
    )
    assert obs_stale[0].is_stale is True
    assert summarize_ci_observations(obs_stale)["status"] == "stale"


def test_github_ci_error_handling():
    def _raise_http(code: int, headers=None):
        def _fn(req, timeout=10):
            raise urllib.error.HTTPError(req.full_url, code, "err", headers or {}, io.BytesIO(b""))

        return _fn

    with pytest.raises(GitHubCIError) as e1:
        fetch_workflow_observations("acme/repo", "a" * 40, urlopen=_raise_http(401))
    assert e1.value.kind == "permission"

    with pytest.raises(GitHubCIError) as e2:
        fetch_workflow_observations(
            "acme/repo", "a" * 40, urlopen=_raise_http(403, {"X-RateLimit-Remaining": "0"})
        )
    assert e2.value.kind == "rate_limit"

    with pytest.raises(GitHubCIError) as e3:
        fetch_workflow_observations("acme/repo", "a" * 40, urlopen=_raise_http(429))
    assert e3.value.kind == "rate_limit"

    def _net(req, timeout=10):
        raise urllib.error.URLError("offline")

    with pytest.raises(GitHubCIError) as e4:
        fetch_workflow_observations("acme/repo", "a" * 40, urlopen=_net)
    assert e4.value.kind == "network"


def test_real_world_eval_sanitization_and_scoring(tmp_path: Path):
    dirty = r"user dev@example.com path C:\Users\alice\proj token=secret123"
    clean = sanitize_text(dirty)
    assert "dev@example.com" not in clean
    assert "alice" not in clean
    assert "secret123" not in clean

    out = tmp_path / "ann.json"
    prepare_annotation_template(DEMO_DIR, out)
    res_pending = score_annotated_dataset(out)
    assert res_pending["status"] == "pending"

    data = json.loads(out.read_text(encoding="utf-8"))
    for e in data["entries"]:
        e["expected_approval"] = e["meridian_blockers"] == 0
    out.write_text(json.dumps(data), encoding="utf-8")
    res_done = score_annotated_dataset(out)
    assert res_done["status"] == "evaluated" and res_done["accuracy"] == 1.0


def test_repeated_req_id_fixed_in_reports():
    rep = build(scan(DEMO_DIR / "export-hidden-failure"))
    for fmt in ("plain", "markdown"):
        text = render(rep, fmt)
        assert "REQ-1 REQ-1" not in text
        assert "REQ-2 REQ-2" not in text


def test_multiframework_maven_gradle_and_banner():
    mvn = classify(
        "mvn test -Dtest=TaxCalculatorTest",
        "$ mvn test -Dtest=TaxCalculatorTest\n[INFO] Tests run: 14, Failures: 0, Errors: 0, Skipped: 0\n[INFO] BUILD SUCCESS\n",
    )
    assert mvn.state == "output_supplied"

    grd_fail = classify(
        "./gradlew :worker:test",
        "$ ./gradlew :worker:test\n> Task :worker:test FAILED\n3 tests completed, 1 failed\n",
    )
    assert grd_fail.state == "failed"

    grd_ok = classify("./gradlew test", "$ ./gradlew test\nBUILD SUCCESSFUL in 6s\nexit code 0\n")
    assert grd_ok.state == "output_supplied"

    banner = classify(
        "pytest tests/py99",
        "$ pytest tests/py99\n=== test session starts ===\ncollected 3 items\n3 passed in 0.12s\n",
    )
    assert banner.state == "output_supplied"

    no_stdout = classify(
        "pytest tests/billing", "Executed pytest tests/billing successfully (no stdout saved)."
    )
    assert no_stdout.state == "claimed"


def test_github_ci_non_object_response_is_typed_error():
    sha = "a" * 40
    for body in ([], "x", None, 5):
        with pytest.raises(GitHubCIError) as err:
            fetch_workflow_observations(
                "acme/repo", sha, urlopen=lambda req, timeout=10, b=body: _FakeResp(b)
            )
        assert err.value.kind == "invalid"


def test_github_ci_tolerates_naive_timestamps_and_non_numeric_run_id():
    sha = "a" * 40
    now, payload = _run_payload(sha)
    payload["workflow_runs"][0]["updated_at"] = "2026-12-21T11:00:00"
    payload["workflow_runs"][0]["id"] = "not-a-number"
    obs = fetch_workflow_observations(
        "acme/repo", sha, now=now, urlopen=lambda req, timeout=10: _FakeResp(payload)
    )
    assert obs[0].age_hours == 1.0
    assert obs[0].run_id == 0
    assert obs[0].provenance.execution_verified is False
