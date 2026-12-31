"""Contract and safety tests for the web dashboard (meridian/web) and its static copy in docs/."""

from __future__ import annotations

import http.client
import json
import re
import shutil
import sys
import threading
from pathlib import Path

import pytest

from meridian.dashboard import dashboard
from meridian.persistence.store import save_review
from meridian.review.llm_reviewer import ScoredIssue, Verdict
from meridian.review.inspection import scan
from meridian.server import DEMO_DIR, WEB_DIR, create_server

ROOT = Path(__file__).resolve().parents[1]
APP_JS = (WEB_DIR / "app.js").read_text(encoding="utf-8")
HOSTILE = '<img src=x onerror=alert(1)>'

# Fields that meridian/web/app.js reads from each API response.
OVERVIEW_KEYS = {
    "mode", "conversations_count", "critical_count", "contradictions_count", "requirements_total",
    "requirements_linked", "commands_total", "commands_with_output", "evidence_distribution",
    "conversations", "outstanding_critical", "system",
}
CONVERSATION_KEYS = {
    "conversation_id", "title", "verdict", "severity", "requirements_linked", "requirements_total",
    "commands_with_output", "commands_total", "issues_total", "distribution", "demo_badge", "demo_tagline",
}
CRITICAL_ITEM_KEYS = {"conversation_id", "text", "reference"}
REVIEW_KEYS = {
    "conversation_id", "verdict", "severity", "summary", "contradictions", "issues", "metrics",
    "requirements", "evidence", "imported_reports", "artifacts", "fingerprints", "limitations",
    "demo_badge",
}
ISSUE_KEYS = {"severity", "text", "reference", "action", "source"}
REQUIREMENT_KEYS = {
    "id", "text", "status", "plan", "task", "walkthrough", "contradictions", "match_method",
    "match_score", "explanation", "recommended_action",
}
EVIDENCE_KEYS = {"command", "state", "lines", "excerpt", "suspicion_reasons", "retried_after_failure",
                 "contradictory", "provenance"}
REPORT_KEYS = {"source_name", "passed", "failures", "errors", "skipped", "time_seconds", "sha256"}
SETTINGS_KEYS = {
    "provider", "model", "gemini_key_set", "api_key_set", "endpoint_configured", "prompt_version",
    "python_version", "base_dir", "db_path", "db_exists", "db_size_bytes", "retention_keep", "security",
}
SECURITY_KEYS = {
    "bind_localhost_only", "command_execution_disabled", "xml_dtd_entity_blocked",
    "test_db_isolation_guard", "artifact_size_limit_kib", "junit_size_limit_kib",
}
SPLIT_KEYS = {"approval", "evidence", "requirements", "performance", "failures", "failure_count"}
APPROVAL_KEYS = {
    "accuracy", "accuracy_ci95", "false_approval_rate", "fp_false_approvals", "expected_blocks",
    "false_rejection_rate", "fn_false_rejections", "expected_approvals",
}
EVIDENCE_METRIC_KEYS = {"macro_f1", "confusion_matrix", "n_labeled"}
PERFORMANCE_KEYS = {"median_ms", "p95_ms", "p95_peak_kib"}
HISTORY_KEYS = {"source", "note", "records", "comparison"}
RECORD_KEYS = {"id", "timestamp", "status", "overall_severity", "summary", "issues"}


@pytest.fixture(scope="module")
def port():
    srv = create_server(demo=True, port=0)
    threading.Thread(target=srv.serve_forever, daemon=True).start()
    yield srv.server_address[1]
    srv.shutdown()
    srv.server_close()


def call(port, method, path, body=None, headers=None):
    """Issue a request the way a same-origin browser fetch() does (Host and Origin both set)."""
    hdrs = {"Origin": f"http://127.0.0.1:{port}", **(headers or {})}
    if method == "GET":
        hdrs.pop("Origin")  # browsers omit Origin on same-origin GET
    conn = http.client.HTTPConnection("127.0.0.1", port, timeout=60)
    try:
        conn.request(method, path, body=body, headers=hdrs)
        resp = conn.getresponse()
        raw = resp.read()
        return resp.status, json.loads(raw) if raw else {}
    finally:
        conn.close()


def has(obj, keys):
    missing = set(keys) - set(obj)
    assert not missing, f"missing keys {sorted(missing)}"


def test_every_api_url_in_app_js_has_a_server_route(port):
    urls = set(re.findall(r'api\(\s*[`"](/api/[^`"?]*)', APP_JS))
    assert urls >= {"/api/overview", "/api/history", "/api/benchmarks", "/api/settings", "/api/benchmarks/run"}
    for url in urls:
        concrete = re.sub(r"\$\{[^}]*\}", "export-hidden-failure", url)
        if url.endswith(("/run", "/junit")):
            continue  # POST routes are exercised below
        status, body = call(port, "GET", concrete)
        assert status == 200, (url, body)


def test_overview_contract(port):
    status, ov = call(port, "GET", "/api/overview")
    assert status == 200
    has(ov, OVERVIEW_KEYS)
    has(ov["system"], {"python", "prompt_version"})
    assert ov["conversations"]
    for conv in ov["conversations"]:
        has(conv, CONVERSATION_KEYS)
        has(conv["distribution"], {"critical"})
    for item in ov["outstanding_critical"]:
        has(item, CRITICAL_ITEM_KEYS)


def test_review_contract(port):
    status, ov = call(port, "GET", "/api/overview")
    for conv in ov["conversations"]:
        status, review = call(port, "GET", f"/api/review/{conv['conversation_id']}")
        assert status == 200
        has(review, REVIEW_KEYS)
        has(review["metrics"], {"digest"})
        for name in ("implementation_plan.md", "task.md", "walkthrough.md"):
            has(review["artifacts"][name], {"present", "content"})
            assert name in review["fingerprints"]
        for item in review["issues"]:
            has(item, ISSUE_KEYS)
        for item in review["requirements"]:
            has(item, REQUIREMENT_KEYS)
        for item in review["evidence"]:
            has(item, EVIDENCE_KEYS)
    assert call(port, "GET", "/api/review/does-not-exist")[0] == 404


def test_history_settings_and_benchmark_contract(port):
    status, hist = call(port, "GET", "/api/history/export-hidden-failure")
    assert status == 200
    has(hist, HISTORY_KEYS)
    assert hist["records"]
    for rec in hist["records"]:
        has(rec, RECORD_KEYS)
    assert call(port, "GET", "/api/history")[0] == 200

    status, settings = call(port, "GET", "/api/settings")
    has(settings, SETTINGS_KEYS)
    has(settings["security"], SECURITY_KEYS)

    status, bench = call(port, "GET", "/api/benchmarks")
    assert status == 200 and bench["runs"]
    for run in bench["runs"].values():
        for split in ("dev", "heldout"):
            has(run["splits"][split], SPLIT_KEYS)
            has(run["splits"][split]["approval"], APPROVAL_KEYS)
            has(run["splits"][split]["evidence"], EVIDENCE_METRIC_KEYS)
            has(run["splits"][split]["performance"], PERFORMANCE_KEYS)
            for failure in run["splits"][split]["failures"]:
                has(failure, {"id", "category", "errors"})


def test_junit_upload_as_the_browser_sends_it(port):
    """Mirror the exact fetch() in app.js: JSON body, Content-Type header, same-origin Origin header."""
    assert 'headers: { "Content-Type": "application/json" }' in APP_JS
    assert "filename: file.name, xml" in APP_JS
    body = json.dumps({"filename": "r.xml", "xml": '<testsuite><testcase classname="a" name="t"/></testsuite>'})
    status, resp = call(port, "POST", "/api/review/export-hidden-failure/junit", body,
                        {"Content-Type": "application/json"})
    assert status == 200
    has(resp, {"imported", "review"})
    for rep in resp["review"]["imported_reports"]:
        has(rep, REPORT_KEYS)
    # Errors must be JSON with an "error" string, which api() turns into a visible toast.
    status, resp = call(port, "POST", "/api/review/export-hidden-failure/junit",
                        json.dumps({"xml": "<!DOCTYPE x [<!ENTITY a 'b'>]><testsuite/>"}),
                        {"Content-Type": "application/json"})
    assert status == 400 and isinstance(resp["error"], str)
    status, resp = call(port, "POST", "/api/review/export-hidden-failure/junit", "{}",
                        {"Content-Type": "application/json", "Origin": "http://evil.example"})
    assert status == 403 and isinstance(resp["error"], str)


def test_benchmark_run_post_matches_frontend_expectations(port):
    status, run = call(port, "POST", "/api/benchmarks/run")
    assert status == 200
    for split in ("dev", "heldout"):
        has(run["splits"][split], SPLIT_KEYS)
        has(run["splits"][split]["approval"], APPROVAL_KEYS)
    status, bench = call(port, "GET", "/api/benchmarks")
    assert "live_run" in bench["runs"]


def test_api_helper_surfaces_server_error_field():
    assert "throw new Error(data.error || `HTTP ${res.status}`)" in APP_JS


@pytest.mark.parametrize("sink", [
    r"\.innerHTML", r"\.outerHTML", r"insertAdjacentHTML", r"document\.write", r"\beval\(", r"new Function",
    r"createContextualFragment", r"javascript:",
])
def test_no_html_injection_sinks_in_frontend(sink):
    for path in (WEB_DIR / "app.js", ROOT / "docs" / "app.js"):
        assert not re.search(sink, path.read_text(encoding="utf-8")), path


def test_el_helper_only_writes_text_nodes():
    helper = APP_JS[APP_JS.index("function el("):APP_JS.index("function showToast")]
    assert "textContent" in helper and "createTextNode" in helper
    assert "innerHTML" not in helper


def test_docs_copy_mirrors_web_assets():
    for name in ("app.js", "styles.css"):
        # Compare modulo line endings so a CRLF checkout (autocrlf) does not fail.
        docs_bytes = (ROOT / "docs" / name).read_bytes().replace(b"\r\n", b"\n")
        assert docs_bytes == (WEB_DIR / name).read_bytes().replace(b"\r\n", b"\n"), (
            f"docs/{name} is stale; regenerate with python scripts/export_static_demo.py (keep docs/vercel.json)"
        )
    docs_html = (ROOT / "docs" / "index.html").read_text(encoding="utf-8")
    for needed in ('<script src="./demo-data.js"></script>', '<script src="./app.js"></script>', 'href="./styles.css"'):
        assert needed in docs_html
    # Every DOM id that app.js looks up must exist in both HTML shells.
    ids = set(re.findall(r'getElementById\("([^"$]+)"\)', APP_JS))
    for html_path in (WEB_DIR / "index.html", ROOT / "docs" / "index.html"):
        html = html_path.read_text(encoding="utf-8")
        for dom_id in ids:
            if dom_id.startswith("art-line-"):
                continue
            assert f'id="{dom_id}"' in html, (html_path, dom_id)


def test_html_shell_accessibility_basics():
    html = (WEB_DIR / "index.html").read_text(encoding="utf-8")
    assert '<html lang="en"' in html
    assert 'name="viewport"' in html
    assert 'aria-label="Select conversation"' in html
    assert 'aria-expanded="false"' in html and 'id="menu-toggle"' in html
    assert 'role="status"' in html and 'aria-live="polite"' in html
    assert "<main" in html and "<h1" in html


def test_keyboard_and_focus_handling_in_frontend():
    """Source-text guard (no JS runtime in CI): flags removal of the handlers, does not exercise them."""
    # Shortcuts must not hijack browser chords such as Ctrl+1 / Ctrl+T.
    assert "e.ctrlKey || e.metaKey || e.altKey" in APP_JS
    # Clickable table rows are reachable and operable by keyboard.
    assert 'tabindex: "0"' in APP_JS and 'e.key === "Enter"' in APP_JS
    # Typing in the requirement filter keeps focus after the view re-renders.
    assert "again.focus()" in APP_JS


def test_history_is_reset_when_the_conversation_changes():
    """Source-text guard: selection state is committed only after the fetches succeed."""
    body = APP_JS[APP_JS.index("async function selectConversation"):APP_JS.index("function switchView")]
    assert "state.historyData = history" in body
    assert body.index("state.activeCid = cid") > body.index("await api(")
    assert 'role: "button"' not in APP_JS


def test_mobile_sidebar_is_not_focusable_while_closed():
    """Source-text guard on the CSS rule."""
    css = (WEB_DIR / "styles.css").read_text(encoding="utf-8")
    mobile = css[css.index("@media (max-width: 780px)"):]
    assert "visibility: hidden" in mobile and ".sidebar.open { visibility: visible" in mobile


# ---- examples/dashboard.html generator (meridian/dashboard.py) ----


def test_dashboard_escapes_hostile_ids_titles_and_history(tmp_path, monkeypatch):
    brain = tmp_path / "brain"
    # '<', '>' and '"' are illegal in Windows filenames; use a legal hostile id there.
    conv_id = "c-'&onerror=alert(1)" if sys.platform == "win32" else f"c-{HOSTILE}"
    conv = brain / conv_id
    shutil.copytree(ROOT / "examples/reviews/search", conv)
    plan = conv / "implementation_plan.md"
    plan.write_text(f"# {HOSTILE} title\n" + plan.read_text(encoding="utf-8"), encoding="utf-8")
    save_review(
        conv.name,
        Verdict("rejected", f"summary {HOSTILE}", [ScoredIssue(f"issue {HOSTILE}", "critical")],
                fingerprints=scan(conv).fingerprints),
        [],
    )
    page = dashboard(brain)
    assert HOSTILE not in page
    assert conv_id not in page
    assert "&lt;img src=x onerror=alert(1)&gt;" in page


def test_dashboard_is_self_contained():
    page = dashboard(DEMO_DIR)
    assert "<script src" not in page and "<link" not in page
    assert 'name="viewport"' in page and '<html lang="en"' in page
    assert re.search(r"https?://", page) is None
