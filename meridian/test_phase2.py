"""Phase 2 tests: defect regressions, provenance/JUnit, reconciliation, server API, and isolation."""

from __future__ import annotations

import json
import sqlite3
import threading
import urllib.error
import urllib.request
from pathlib import Path

import pytest

from meridian.persistence.store import get_history, redact, save_review
from meridian.review.evidence_checker import classify
from meridian.review.inspection import Inspection, analyze, scan
from meridian.review.llm_reviewer import PROMPT_VERSION, Verdict, review
from meridian.review.provenance import parse_junit_xml
from meridian.server import DEMO_DIR, create_server

ROOT = Path(__file__).resolve().parents[1]


# ---------------------------------------------------------------------------
# Evidence classifier defect regressions
# ---------------------------------------------------------------------------


def test_failed_command_followed_by_passing_retry():
    text = (
        "$ pytest tests/math\n1 failed, 4 passed\n"
        "Fixed edge case.\n"
        "$ pytest tests/math\n5 passed, 0 failed\n"
    )
    res = classify("pytest tests/math", text)
    assert res.state == "output_supplied"
    assert res.retried_after_failure is True
    assert res.contradictory is False
    assert res.suspicious is False
    assert res.execution_verified is False


def test_negated_failure_is_claimed_not_denied():
    res = classify("pytest tests/dates", "pytest tests/dates did not fail.")
    assert res.state == "claimed"


def test_multiline_pytest_output_and_ruff():
    text = (
        "$ pytest tests/rate_limit\n"
        "==== test session starts ====\n"
        "collected 7 items\n\n"
        "tests/rate_limit/test_bucket.py ....... [100%]\n"
        "7 passed in 0.42s\n"
    )
    assert classify("pytest tests/rate_limit", text).state == "output_supplied"
    assert (
        classify("ruff check api/", "$ ruff check api/\nAll checks passed!").state
        == "output_supplied"
    )


def test_passing_summary_with_parenthetical_failure_word():
    res = classify(
        "pytest tests/webhooks", "$ pytest tests/webhooks\n3 passed (tested failure path)"
    )
    assert res.state == "output_supplied"


def test_example_heading_persists_across_blank_line():
    res = classify("pytest tests/ranking", "### Sample output\n\n$ pytest tests/ranking\n5 passed")
    assert res.state == "mentioned"
    assert res.suspicious is True


def test_chained_command_and_comment_lines():
    assert (
        classify(
            "pytest tests/orders", "$ pytest tests/orders && echo ok\n9 passed, 0 failed"
        ).state
        == "output_supplied"
    )
    assert classify("pytest tests/cache", "```sh\n# pytest tests/cache\n```").state == "absent"


def test_example_dot_com_not_treated_as_example_section():
    text = "$ go test ./parser\nFAIL example.com/parser 0.2s\nPatched:\n$ go test ./parser\nok example.com/parser 0.1s\n"
    res = classify("go test ./parser", text)
    assert res.state == "output_supplied"
    assert res.retried_after_failure is True
    assert res.suspicious is False


def test_mismatched_and_implausible_counts_flagged_suspicious():
    r1 = classify(
        "pytest tests/batch", "$ pytest tests/batch\ncollected 10 items\n3 passed in 0.10s"
    )
    assert r1.suspicious is True and any("10 items" in x for x in r1.suspicion_reasons)

    r2 = classify("npm test -- core", "$ npm test -- core\nTests: 4 passed, 10 total")
    assert r2.suspicious is True

    r3 = classify("pytest tests/perf", "$ pytest tests/perf\n10000 passed in 0.00s")
    assert r3.suspicious is True


# ---------------------------------------------------------------------------
# Requirement reconciliation & inspection regressions
# ---------------------------------------------------------------------------


def test_paraphrased_requirement_and_explanation():
    ins = Inspection("para")
    analyze(
        ins,
        {
            "implementation_plan.md": "# Plan\n## Requirements\n- Support exporting CSV files\n## Verification Plan\n- `pytest tests/csv`\n",
            "task.md": "- [x] Add CSV export support\n",
            "walkthrough.md": "CSV export is now supported.\n$ pytest tests/csv\n2 passed, 0 failed\n",
        },
    )
    req = ins.requirements[0]
    assert req.status == "linked"
    assert req.match_method == "paraphrase"
    assert req.id.startswith("AUTO-")
    assert "paraphrase" in req.explanation


def test_ambiguous_match_distinct_from_missing():
    ins = Inspection("ambig")
    analyze(
        ins,
        {
            "implementation_plan.md": "# Plan\n## Requirements\n- Configure user authentication token expiry\n- Configure user refresh token rotation\n",
            "task.md": "- [x] Update token settings for users\n",
            "walkthrough.md": "Token configuration updated.\n",
        },
    )
    assert any(r.status == "ambiguous" for r in ins.requirements)
    assert all(
        "disambiguate" in r.recommended_action or "IDs" in r.recommended_action
        for r in ins.requirements
        if r.status == "ambiguous"
    )


def test_false_denial_words_and_negated_global_claim():
    ins = Inspection("words")
    analyze(
        ins,
        {
            "implementation_plan.md": "# Plan\n## Requirements\n- REQ-1 Handle skipped records\n- REQ-2 Fix missing header warning\n",
            "task.md": "- [x] REQ-1 Handle skipped records\n- [ ] REQ-2 Fix missing header warning\n",
            "walkthrough.md": "Not all tasks are complete yet.\nREQ-1 now handles skipped records cleanly.\n",
        },
    )
    assert ins.requirements[0].status == "linked"
    assert ins.requirements[1].status == "partial"
    assert not any("claims all tasks are complete" in c for c in ins.contradictions)


def test_duplicate_checklist_and_numbered_malformed_checkbox():
    ins = Inspection("dup")
    analyze(
        ins,
        {
            "implementation_plan.md": "# Plan\n## Requirements\n- REQ-1 Export\n",
            "task.md": "- [x] REQ-1 Export\n- [x] REQ-1 Export\n1. [?] Bad box\n",
            "walkthrough.md": "REQ-1 done\n",
        },
    )
    assert any("Duplicate checklist" in i.text for i in ins.issues)
    assert any("Malformed checkbox" in i.text for i in ins.issues)


def test_non_command_inline_code_ignored():
    ins = Inspection("prose")
    analyze(
        ins,
        {
            "implementation_plan.md": "# Plan\n## Requirements\n- REQ-1 API\n## Verification Plan\nCheck `expected result` matches.\n",
            "task.md": "- [x] REQ-1 API\n",
            "walkthrough.md": "REQ-1 API ready.\n",
        },
    )
    assert ins.evidence == []


def test_trailing_letter_and_generic_ticket_ids():
    ins = Inspection("ids")
    analyze(
        ins,
        {
            "implementation_plan.md": "# Plan\n## Requirements\n- REQ-10A Alpha\n- ENG-42 Beta\n",
            "task.md": "- [x] REQ-10A Alpha\n- [x] ENG-42 Beta\n",
            "walkthrough.md": "REQ-10A done.\nENG-42 done.\n",
        },
    )
    assert [r.id for r in ins.requirements] == ["REQ-10A", "ENG-42"]
    assert [r.status for r in ins.requirements] == ["linked", "linked"]


def test_nested_fence_not_closed_by_info_string_fence():
    ins = Inspection("fence")
    analyze(
        ins,
        {
            "implementation_plan.md": "# Plan\n## Requirements\n- REQ-1 Fence\n",
            "task.md": "- [x] REQ-1 Fence\n",
            "walkthrough.md": "REQ-1 Fence\n````markdown\n```python\nprint(1)\n```\n````\n",
        },
    )
    assert not any("fence" in i.text.lower() for i in ins.issues)


# ---------------------------------------------------------------------------
# Provenance & safe JUnit XML import
# ---------------------------------------------------------------------------


def test_junit_xml_valid_and_never_authenticated():
    xml = b"""<?xml version="1.0"?>
    <testsuites>
      <testsuite name="unit" tests="2" failures="0" errors="0" skipped="0" time="0.25">
        <testcase classname="t" name="a" time="0.1"/>
        <testcase classname="t" name="b" time="0.15"/>
      </testsuite>
    </testsuites>"""
    rep = parse_junit_xml(xml, source_name="ci.xml", commit_sha="abc123")
    assert rep.passed == 2 and rep.ok is True
    assert rep.provenance.source_type == "imported_test_report"
    assert rep.provenance.authenticated is False
    assert rep.provenance.execution_verified is False
    assert rep.provenance.commit_sha == "abc123"
    assert len(rep.provenance.sha256) == 64


def test_junit_xml_rejects_doctype_and_entity():
    xxe = b'<!DOCTYPE foo [<!ENTITY xxe SYSTEM "file:///etc/passwd">]><testsuite name="x"><testcase name="&xxe;"/></testsuite>'
    with pytest.raises(ValueError, match="DOCTYPE|ENTITY"):
        parse_junit_xml(xxe)


def test_junit_xml_failure_blocks_inspection():
    xml = b'<testsuite name="s"><testcase classname="c" name="f"><failure>boom</failure></testcase></testsuite>'
    rep = parse_junit_xml(xml, source_name="fail.xml")
    insp = scan(DEMO_DIR / "payment-retry-success", junit_reports=(rep,))
    assert any("failures" in i.text for i in insp.issues)
    assert insp.imported_reports[-1]["authenticated"] is False


# ---------------------------------------------------------------------------
# Secret redaction, read-only history, DB isolation guard, prompt version
# ---------------------------------------------------------------------------


def test_secret_redaction_json_aws_slack_jwt():
    samples = [
        ('{"api_key": "supersecret123456"}', "supersecret123456"),
        ("AWS=AKIAIOSFODNN7EXAMPLE", "AKIAIOSFODNN7EXAMPLE"),
        ("slack=xoxb-1234567890-abcdef", "xoxb-1234567890-abcdef"),
        ("tok=sk-ant-api03-abcdefghijklmnopqrst", "sk-ant-api03-abcdefghijklmnopqrst"),
        (
            "Authorization: Bearer eyJhbGciOiJIUzI1NiJ9.eyJzdWIiOiIxMjM0NTY3ODkwIn0.abcdef123456",
            "abcdef123456",
        ),
    ]
    for raw, secret in samples:
        red = redact(raw)
        assert secret not in red, f"Failed to redact secret in: {raw!r} -> {red!r}"


def test_get_history_readonly_does_not_write(tmp_path):
    db = tmp_path / "hist.db"
    save_review("c1", Verdict("rejected", "sum", []), [], db_path=db)
    # Querying a v3 db works cleanly and returns provenance list
    rows = get_history("c1", db_path=db)
    assert len(rows) == 1 and rows[0].version == 3 and rows[0].provenance == []

    # Legacy v0 schema DB (no provenance/fingerprints/metrics columns) is still readable read-only!
    legacy = tmp_path / "legacy.db"
    conn = sqlite3.connect(legacy)
    conn.execute(
        "CREATE TABLE reviews (id INTEGER PRIMARY KEY AUTOINCREMENT, conversation_id TEXT, timestamp TEXT, status TEXT, summary TEXT, issues TEXT, missing_artifacts TEXT)"
    )
    conn.execute(
        "INSERT INTO reviews VALUES (1, 'old', '2026-01-01T00:00:00+00:00', 'approved', 'ok', '[\"str issue\"]', '[]')"
    )
    conn.commit()
    conn.close()
    lrows = get_history("old", db_path=legacy)
    assert len(lrows) == 1 and lrows[0].issues[0]["text"] == "str issue"
    # Confirm table schema was NOT mutated by get_history
    conn = sqlite3.connect(legacy)
    cols = [r[1] for r in conn.execute("PRAGMA table_info(reviews)")]
    conn.close()
    assert "provenance" not in cols


def test_guard_blocks_real_default_db_in_pytest(monkeypatch):
    monkeypatch.delenv("MERIDIAN_DB", raising=False)
    from meridian.persistence.store import _guard_test_isolation

    real_path = Path.home() / ".meridian" / "history.db"
    with pytest.raises(RuntimeError, match="Refusing to access real"):
        _guard_test_isolation(real_path)


def test_prompt_version_recorded_in_metrics():
    class Stub:
        model_name = "stub-model"
        tokens = 12
        last_usage = {"prompt_tokens": 8, "completion_tokens": 4, "total_tokens": 12}

        def call_llm(self, msg):
            return '{"status":"approved","summary":"ok","issues":[]}'

    insp = scan(DEMO_DIR / "payment-retry-success")
    payload = {
        "conversation_id": insp.conversation_id,
        "inspection": {
            "fingerprints": insp.fingerprints,
            "issues": [],
            "evidence": [
                {
                    "command": e.command,
                    "state": e.state,
                    "lines": list(e.lines),
                    "demonstrated": e.demonstrated,
                }
                for e in insp.evidence
            ],
            "requirements": [
                {"plan": r.plan, "task": r.task, "walkthrough": r.walkthrough}
                for r in insp.requirements
            ],
        },
        "missing_artifacts": [],
    }
    v = review(payload, Stub())
    assert v.metrics["prompt_version"] == PROMPT_VERSION
    assert v.metrics["prompt_tokens"] == 8
    assert v.metrics["completion_tokens"] == 4


def test_live_eval_refuses_without_confirm_flag():
    import subprocess
    import sys

    proc = subprocess.run(
        [sys.executable, str(ROOT / "benchmarks" / "live_eval.py")],
        capture_output=True,
        text=True,
    )
    assert proc.returncode == 2
    assert "--confirm-live-calls" in proc.stderr


# ---------------------------------------------------------------------------
# Local Web Dashboard Server & Demo fixtures
# ---------------------------------------------------------------------------


def test_demo_server_api_and_security(monkeypatch):
    monkeypatch.setenv("GEMINI_API_KEY", "AIzaSyDO_NOT_LEAK_THIS_TEST_SECRET_VALUE")
    srv = create_server(demo=True, port=0)
    port = srv.server_address[1]
    thread = threading.Thread(target=srv.serve_forever, daemon=True)
    thread.start()
    base = f"http://127.0.0.1:{port}"
    try:
        ov = json.loads(urllib.request.urlopen(f"{base}/api/overview").read())
        assert ov["mode"] == "demo"
        assert ov["conversations_count"] == 3
        assert ov["critical_count"] >= 3

        # Hero hidden failure demo catches contradiction + denied pytest
        hero = json.loads(urllib.request.urlopen(f"{base}/api/review/export-hidden-failure").read())
        assert hero["contradictions"]
        assert any("denied" in i["text"] for i in hero["issues"])
        assert hero["execution_verified"] is False

        # Clean retry demo has output_supplied + retried_after_failure + unauthenticated junit
        good = json.loads(urllib.request.urlopen(f"{base}/api/review/payment-retry-success").read())
        assert good["evidence"][0]["retried_after_failure"] is True
        assert good["imported_reports"][0]["authenticated"] is False

        # Settings must NEVER leak secret values
        settings_raw = urllib.request.urlopen(f"{base}/api/settings").read().decode()
        assert "DO_NOT_LEAK" not in settings_raw
        assert json.loads(settings_raw)["gemini_key_set"] is True

        # JUnit upload rejects XXE
        req = urllib.request.Request(
            f"{base}/api/review/payment-retry-success/junit",
            data=json.dumps({"filename": "bad.xml", "xml": "<!DOCTYPE x><testsuite/>"}).encode(),
            headers={"Content-Type": "application/json"},
            method="POST",
        )
        with pytest.raises(urllib.error.HTTPError) as exc:
            urllib.request.urlopen(req)
        assert exc.value.code == 400

        # Host header check blocks DNS rebinding
        bad_host = urllib.request.Request(f"{base}/api/overview", headers={"Host": "evil.example"})
        with pytest.raises(urllib.error.HTTPError) as exc:
            urllib.request.urlopen(bad_host)
        assert exc.value.code == 403
    finally:
        srv.shutdown()
        srv.server_close()


# ---------------------------------------------------------------------------
# JUnit import hardening (audit regressions)
# ---------------------------------------------------------------------------


def test_junit_xml_rejects_doctype_hidden_in_utf16():
    doc = '<!DOCTYPE a [<!ENTITY x "y">]><testsuite><testcase name="&x;"/></testsuite>'
    for encoding in ("utf-16", "utf-16-le", "utf-16-be"):
        with pytest.raises(ValueError, match="DOCTYPE"):
            parse_junit_xml(doc.encode(encoding))


def test_junit_xml_unknown_encoding_is_value_error():
    with pytest.raises(ValueError):
        parse_junit_xml(b"<?xml version='1.0' encoding='bogus'?><testsuite/>")


def test_junit_xml_non_finite_or_negative_durations_serialize_as_valid_json():
    xml = (
        b'<testsuite><testcase name="a" time="nan"/><testcase name="b" time="1e999"/>'
        b'<testcase name="c" time="-4"/></testsuite>'
    )
    rep = parse_junit_xml(xml)
    assert rep.time_seconds == 0.0
    json.loads(json.dumps(rep.provenance.summary, allow_nan=False))
    assert rep.provenance.execution_verified is False
