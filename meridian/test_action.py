"""Tests for the GitHub Action logic: comment building, sticky marker, truncation, secret redaction."""

from __future__ import annotations

import json
import re
import shutil
import urllib.error
from pathlib import Path

import pytest
import yaml

from meridian import action
from meridian.server import MeridianState, create_server

ROOT = Path(__file__).resolve().parent.parent
DEMO = Path(__file__).resolve().parent / "demo" / "export-hidden-failure"
FAKE_KEY = "AI" + "za" + "A" * 35  # built at runtime so no key-like literal lives in the repo


def _data(**overrides):
    base = {
        "conversation_id": "c1",
        "verdict": "REVIEW_REQUIRED",
        "severity": "critical",
        "summary": "1 blockers.",
        "execution_verified": False,
        "issues": [
            {
                "severity": "critical",
                "text": "Incomplete task",
                "source": "task.md",
                "reference": "task.md:4",
            }
        ],
        "limitations": "Text cannot verify execution.",
    }
    base.update(overrides)
    return base


def test_comment_has_sticky_marker_first_and_never_claims_execution():
    body = action.build_comment(_data(execution_verified=True), env={})
    assert body.splitlines()[0] == action.MARKER
    assert "Review required" in body
    assert "Incomplete task" in body


def test_truncation_respects_github_limit_and_keeps_marker():
    body = action.build_comment(_data(summary="x" * 200_000), env={})
    assert len(body) <= action.MAX_COMMENT_CHARS
    assert body.startswith(action.MARKER)
    assert "truncated" in body


def test_redaction_removes_env_secret_and_key_patterns():
    env = {"GEMINI_API_KEY": "supersecretvalue123"}
    text = f"a supersecretvalue123 b {FAKE_KEY} c ghp_{'a' * 30} api_key=abcdef123456"
    out = action.redact(text, env)
    for leaked in ("supersecretvalue123", FAKE_KEY, "ghp_" + "a" * 30, "abcdef123456"):
        assert leaked not in out
    body = action.build_comment(_data(summary=text), env=env)
    assert "supersecretvalue123" not in body and FAKE_KEY not in body


@pytest.mark.parametrize(
    "fail_on,verdict,severity,expected",
    [
        ("none", "REVIEW_REQUIRED", "critical", False),
        ("critical", "REVIEW_REQUIRED", "critical", True),
        ("critical", "REVIEW_REQUIRED", "moderate", False),
        ("moderate", "REVIEW_REQUIRED", "critical", True),
        ("minor", "APPROVED", "none", False),
        ("not-approved", "REVIEW_REQUIRED", "none", True),
        ("not-approved", "APPROVED", "none", False),
    ],
)
def test_should_fail_threshold(fail_on, verdict, severity, expected):
    assert action.should_fail(fail_on, verdict, severity) is expected


def test_normalize_verdict_strips_unsafe_characters():
    assert action.normalize_verdict("review required") == "REVIEW_REQUIRED"
    cleaned = action.normalize_verdict("x\n::set-output y=1")
    assert cleaned and all(ch.isupper() or ch == "_" for ch in cleaned)
    assert action.normalize_verdict(None) == "REVIEW_REQUIRED"


def test_discover_explicit_and_auto(tmp_path):
    nested = tmp_path / "a" / "b"
    nested.mkdir(parents=True)
    (nested / "task.md").write_text("- [ ] x\n")
    (tmp_path / "node_modules").mkdir()
    (tmp_path / "node_modules" / "task.md").write_text("x")
    assert action.discover("", tmp_path) == nested.resolve()
    assert action.discover("a", tmp_path) == (tmp_path / "a").resolve()
    with pytest.raises(FileNotFoundError):
        action.discover("missing", tmp_path)
    (tmp_path / "empty").mkdir()
    with pytest.raises(FileNotFoundError):
        action.discover("", tmp_path / "empty")


def test_pr_number_skips_forks_and_non_pr():
    event = {"pull_request": {"number": 7, "head": {"repo": {"full_name": "o/r"}}}}
    assert action.pr_number_from_event(event, "o/r") == 7
    assert action.pr_number_from_event(event, "other/r") is None
    assert (
        action.pr_number_from_event(
            {"pull_request": {"number": 7, "head": {"repo": {"full_name": "fork/r"}}}}, "o/r"
        )
        is None
    )
    assert action.pr_number_from_event({}, "o/r") is None


def test_run_offline_without_key_keeps_execution_unverified(tmp_path, monkeypatch):
    out = tmp_path / "out"
    out.mkdir()
    gh_out = tmp_path / "gh_output"
    summary = tmp_path / "summary.md"
    env = {
        "GITHUB_WORKSPACE": str(ROOT),
        "MERIDIAN_PATH": str(DEMO),
        "MERIDIAN_FAIL_ON": "critical",
        "MERIDIAN_OUT_DIR": str(out),
        "GITHUB_OUTPUT": str(gh_out),
        "GITHUB_STEP_SUMMARY": str(summary),
    }
    monkeypatch.setenv("GITHUB_OUTPUT", str(gh_out))
    assert action.cmd_run(env) == 0
    outputs = dict(line.split("=", 1) for line in gh_out.read_text().splitlines())
    assert outputs["verdict"] == "REVIEW_REQUIRED"
    assert outputs["exit-code"] == "1"
    assert outputs["should-fail"] == "true"
    comment = Path(outputs["report-path"]).read_text()
    assert comment.startswith(action.MARKER)
    assert "Execution verified:** false" in comment
    assert action.MARKER not in summary.read_text()


def test_run_rejects_bad_fail_on_and_missing_path(tmp_path):
    assert action.cmd_run({"MERIDIAN_FAIL_ON": "bogus"}) == 2
    env = {"GITHUB_WORKSPACE": str(tmp_path), "MERIDIAN_OUT_DIR": str(tmp_path)}
    assert action.cmd_run({**env, "MERIDIAN_PATH": "nope"}) == 2


def test_path_and_junit_are_confined_to_workspace(tmp_path, capsys):
    ws = tmp_path / "ws"
    shutil.copytree(DEMO, ws / "art")
    outside = tmp_path / "outside"
    shutil.copytree(DEMO, outside)
    (outside / "r.xml").write_text("<testsuite/>")
    base = {"GITHUB_WORKSPACE": str(ws), "MERIDIAN_OUT_DIR": str(tmp_path)}
    for bad in ("../outside", str(outside), "art/../../outside"):
        assert action.cmd_run({**base, "MERIDIAN_PATH": bad}) == 2
        assert "escapes the workspace" in capsys.readouterr().err
    for bad in ("../outside/r.xml", str(outside / "r.xml")):
        assert action.cmd_run({**base, "MERIDIAN_PATH": "art", "MERIDIAN_JUNIT": bad}) == 2
        assert "escapes the workspace" in capsys.readouterr().err
    assert action.cmd_run({**base, "MERIDIAN_PATH": "art"}) == 0


def test_symlink_escaping_workspace_is_rejected(tmp_path):
    ws = tmp_path / "ws"
    ws.mkdir()
    outside = tmp_path / "outside"
    outside.mkdir()
    try:
        (ws / "link").symlink_to(outside, target_is_directory=True)
    except (OSError, NotImplementedError):
        pytest.skip("symlinks unavailable")
    with pytest.raises(ValueError):
        action.discover("link", ws)


def test_mentions_in_artifact_text_are_neutralized():
    data = _data(
        summary="ping @octocat and @org/team, see #123 and https://example.org",
        issues=[
            {"severity": "critical", "text": "cc @someone", "source": "task.md", "reference": "t"}
        ],
    )
    body = action.build_comment(data, "full @report mention at www.example.org")
    assert "@\u200boctocat" in body and "@\u200borg/team" in body and "@\u200bsomeone" in body
    assert "@\u200breport" in body
    assert "#\u200b123" in body and "https\u200b://example.org" in body
    assert "www\u200b.example.org" in body
    assert action.neutralize_comment_links(body) == body
    assert not re.search(r"@(?=\w)", body)
    assert action.neutralize_mentions(action.neutralize_mentions("@a")) == "@\u200ba"


def _comment_env(tmp_path, event):
    (tmp_path / "event.json").write_text(json.dumps(event))
    (tmp_path / "c.md").write_text(action.MARKER + "\nhello")
    return {
        "GITHUB_TOKEN": "tok-not-real",
        "GITHUB_REPOSITORY": "o/r",
        "GITHUB_EVENT_PATH": str(tmp_path / "event.json"),
        "MERIDIAN_COMMENT_FILE": str(tmp_path / "c.md"),
    }


PR_EVENT = {"pull_request": {"number": 3, "head": {"repo": {"full_name": "o/r"}}}}


def test_comment_creates_then_updates_single_sticky(tmp_path):
    calls = []

    def fake_api(method, url, token, payload=None):
        calls.append((method, url))
        return []

    assert action.cmd_comment(_comment_env(tmp_path, PR_EVENT), api=fake_api) == 0
    assert calls[-1] == ("POST", "https://api.github.com/repos/o/r/issues/3/comments")

    calls.clear()

    def fake_api_existing(method, url, token, payload=None):
        calls.append((method, url))
        if method == "GET":
            return [{"id": 99, "user": {"type": "Bot"}, "body": action.MARKER + "\nold"}]
        return None

    assert action.cmd_comment(_comment_env(tmp_path, PR_EVENT), api=fake_api_existing) == 0
    assert calls[-1] == ("PATCH", "https://api.github.com/repos/o/r/issues/comments/99")


def test_comment_ignores_marker_from_non_bot(tmp_path):
    calls = []

    def fake_api(method, url, token, payload=None):
        calls.append(method)
        return (
            [{"id": 5, "user": {"type": "User"}, "body": action.MARKER}]
            if method == "GET"
            else None
        )

    action.cmd_comment(_comment_env(tmp_path, PR_EVENT), api=fake_api)
    assert calls[-1] == "POST"


def test_comment_skips_fork_pr_and_survives_forbidden(tmp_path, capsys):
    fork = {"pull_request": {"number": 3, "head": {"repo": {"full_name": "fork/r"}}}}

    def boom(*a, **k):
        raise AssertionError("must not call API")

    assert action.cmd_comment(_comment_env(tmp_path, fork), api=boom) == 0

    def forbidden(*a, **k):
        raise urllib.error.HTTPError("u", 403, "Forbidden", {}, None)  # type: ignore[arg-type]

    assert action.cmd_comment(_comment_env(tmp_path, PR_EVENT), api=forbidden) == 0
    captured = capsys.readouterr().out
    assert "HTTP 403" in captured
    assert "tok-not-real" not in captured


def test_comment_refuses_plain_http_api_url(tmp_path):
    env = _comment_env(tmp_path, PR_EVENT)
    env["GITHUB_API_URL"] = "http://evil.example"

    def boom(*a, **k):
        raise AssertionError("token must not be sent over http")

    assert action.cmd_comment(env, api=boom) == 0


def test_action_and_workflow_yaml_shape():
    spec = yaml.safe_load((ROOT / "action.yml").read_text())
    assert spec["runs"]["using"] == "composite"
    assert {"path", "junit", "gemini-api-key", "comment", "fail-on"} <= set(spec["inputs"])
    assert spec["inputs"]["gemini-api-key"]["default"] == ""
    assert {"verdict", "exit-code", "report-path"} <= set(spec["outputs"])
    for step in spec["runs"]["steps"]:
        assert "run" not in step or step.get("shell")
        assert "${{" not in step.get("run", ""), (
            "inputs must reach shell via env, not interpolation"
        )
    wf = yaml.safe_load((ROOT / ".github" / "workflows" / "meridian-review.yml").read_text())
    assert wf["permissions"] == {"contents": "read"}
    assert wf["jobs"]["meridian"]["permissions"]["pull-requests"] == "write"


def test_settings_reports_bind_host_honestly():
    local = MeridianState(DEMO.parent, demo=True)
    assert local.get_settings_payload()["security"]["bind_localhost_only"] is True
    exposed = MeridianState(DEMO.parent, demo=True, host="0.0.0.0")
    assert exposed.get_settings_payload()["security"]["bind_localhost_only"] is False


def test_container_host_binding_is_opt_in_and_localhost_host_header_still_works():
    import http.client
    import threading

    assert create_server(demo=True, port=0).server_address[0] == "127.0.0.1"
    srv = create_server(demo=True, host="0.0.0.0", port=0)
    threading.Thread(target=srv.serve_forever, daemon=True).start()
    try:
        port = srv.server_address[1]
        assert srv.server_address[0] == "0.0.0.0"
        for host, status in (("localhost:8765", 200), ("evil.example", 403)):
            conn = http.client.HTTPConnection("127.0.0.1", port, timeout=10)
            conn.request("GET", "/api/settings", headers={"Host": host})
            resp = conn.getresponse()
            body = resp.read()
            conn.close()
            assert resp.status == status
            if status == 200:
                assert json.loads(body)["security"]["bind_localhost_only"] is False
    finally:
        srv.shutdown()
        srv.server_close()


def test_dockerfile_only_container_sets_non_loopback_host():
    dockerfile = (ROOT / "Dockerfile").read_text()
    assert 'CMD ["serve", "--demo", "--host", "0.0.0.0"]' in dockerfile
    assert "USER meridian" in dockerfile
    assert 'ENTRYPOINT ["meridian"]' in dockerfile
