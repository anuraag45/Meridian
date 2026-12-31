"""Regression tests for the local web server: hostile input must never yield a 500 or a traceback."""

from __future__ import annotations

import http.client
import json
import socket
import sys
import threading

import pytest

from meridian.server import MAX_UPLOADED_JUNIT_PER_CONVERSATION, create_server, serve

GOOD_XML = '<testsuite><testcase classname="a" name="t"/></testsuite>'


@pytest.fixture
def demo_port():
    srv = create_server(demo=True, port=0)
    threading.Thread(target=srv.serve_forever, daemon=True).start()
    try:
        yield srv.server_address[1]
    finally:
        srv.shutdown()
        srv.server_close()


def _request(port, method, path, body=None, headers=None):
    conn = http.client.HTTPConnection("127.0.0.1", port, timeout=10)
    try:
        hdrs = dict(headers or {})
        conn.request(method, path, body=body, headers=hdrs)
        resp = conn.getresponse()
        return resp.status, resp.getheader("Content-Type"), resp.read()
    finally:
        conn.close()


def _post_junit(port, payload, headers=None):
    raw = payload if isinstance(payload, bytes) else json.dumps(payload).encode()
    return _request(port, "POST", "/api/review/export-hidden-failure/junit", raw, headers)


@pytest.mark.parametrize("payload", [[], "x", None, 5, {"xml": 5}, {"xml": None}, {}])
def test_junit_upload_rejects_non_object_or_non_string_xml(demo_port, payload):
    status, _, body = _post_junit(demo_port, payload)
    assert status == 400
    assert "error" in json.loads(body)


def test_junit_upload_still_accepts_valid_report(demo_port):
    status, _, body = _post_junit(demo_port, {"xml": GOOD_XML, "filename": "../../r.xml"})
    assert status == 200
    assert json.loads(body)["imported"]["tests"] == 1


@pytest.mark.parametrize("origin", ["http://evil.example", "null", "http://127.0.0.1:1"])
def test_cross_origin_posts_are_rejected(demo_port, origin):
    status, _, _ = _post_junit(demo_port, {"xml": GOOD_XML}, {"Origin": origin})
    assert status == 403
    status, _, _ = _request(demo_port, "POST", "/api/benchmarks/run", headers={"Origin": origin})
    assert status == 403


def test_same_origin_post_is_allowed(demo_port):
    origin = f"http://127.0.0.1:{demo_port}"
    status, _, _ = _post_junit(demo_port, {"xml": GOOD_XML}, {"Origin": origin})
    assert status == 200


@pytest.mark.parametrize(
    "host,expected",
    [("[::1]:8765", 200), ("[evil::1]:80", 403), ("evil.example", 403), ("localhost:1", 200)],
)
def test_host_header_parsing_handles_ipv6_brackets(demo_port, host, expected):
    status, _, _ = _request(demo_port, "GET", "/api/settings", headers={"Host": host})
    assert status == expected


@pytest.mark.parametrize("method", ["PUT", "DELETE", "PATCH", "OPTIONS", "HEAD"])
def test_unsupported_methods_return_json_405(demo_port, method):
    status, ctype, _ = _request(demo_port, method, "/api/settings")
    assert status == 405
    assert ctype.startswith("application/json")


def test_405_advertises_allowed_methods(demo_port):
    conn = http.client.HTTPConnection("127.0.0.1", demo_port, timeout=10)
    try:
        conn.request("PUT", "/api/settings")
        resp = conn.getresponse()
        resp.read()
        assert resp.status == 405 and resp.getheader("Allow") == "GET, POST"
    finally:
        conn.close()


def test_post_without_origin_header_is_accepted(demo_port):
    # Documented trade-off for a loopback tool: non-browser clients send no Origin.
    status, _, _ = _post_junit(demo_port, {"xml": GOOD_XML})
    assert status != 403


def test_missing_static_asset_is_404_but_spa_routes_serve_index(demo_port):
    assert _request(demo_port, "GET", "/missing.png")[0] == 404
    status, ctype, _ = _request(demo_port, "GET", "/some/route")
    assert status == 200 and ctype.startswith("text/html")


def test_settings_survive_invalid_retention_env(demo_port, monkeypatch):
    monkeypatch.setenv("MERIDIAN_KEEP", "not-a-number")
    status, _, body = _request(demo_port, "GET", "/api/settings")
    assert status == 200
    assert json.loads(body)["retention_keep"] == 0


def test_unexpected_handler_error_is_json_500_without_traceback(demo_port, monkeypatch):
    def boom(self):
        raise RuntimeError("secret internal detail")

    monkeypatch.setattr("meridian.server.MeridianState.get_benchmarks_payload", boom)
    status, ctype, body = _request(demo_port, "GET", "/api/benchmarks")
    assert status == 500
    assert ctype.startswith("application/json")
    assert b"secret internal detail" not in body and b"Traceback" not in body


def test_uploaded_junit_reports_are_capped():
    from pathlib import Path

    from meridian.server import MeridianState

    state = MeridianState(Path("."))
    for i in range(MAX_UPLOADED_JUNIT_PER_CONVERSATION + 5):
        state.add_junit("c", i)
    assert state.uploaded_junit["c"] == list(range(5, MAX_UPLOADED_JUNIT_PER_CONVERSATION + 5))


@pytest.mark.skipif(
    sys.platform == "win32", reason="Windows SO_REUSEADDR allows binding a port already in use"
)
def test_serve_reports_port_in_use_without_traceback(capsys):
    with socket.socket() as busy:
        busy.bind(("127.0.0.1", 0))
        busy.listen()
        assert serve(demo=True, port=busy.getsockname()[1]) == 2
    assert "Cannot start server" in capsys.readouterr().err


def test_serve_rejects_out_of_range_port(capsys):
    assert serve(demo=True, port=99999) == 2
    assert "Cannot start server" in capsys.readouterr().err


def test_benchmarks_absent_returns_clear_json_not_500(demo_port, monkeypatch, tmp_path):
    # An installed package has no benchmarks/ directory next to it.
    monkeypatch.setattr("meridian.server.BENCH_DIR", tmp_path / "missing")
    status, _, body = _request(demo_port, "GET", "/api/benchmarks")
    data = json.loads(body)
    assert status == 200
    assert data["runs"] == {} and "source checkout" in data["message"]
    status, ctype, body = _request(demo_port, "POST", "/api/benchmarks/run", b"")
    assert status == 404
    assert ctype.startswith("application/json")
    assert "source checkout" in json.loads(body)["error"]
