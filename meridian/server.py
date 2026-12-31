"""Interactive localhost web application sharing Meridian's Python review engine.

Security invariants:
- Binds strictly to loopback (127.0.0.1) by default.
- Validates Host header to defend against DNS rebinding.
- Never executes commands from reviewed artifacts or imported files.
- Never exposes API keys or credential values in diagnostics endpoints.
- Sets strict Content-Security-Policy and X-Content-Type-Options headers.
"""

from __future__ import annotations

import json
import mimetypes
import os
import sys
import threading
import webbrowser
from collections import Counter
from http import HTTPStatus
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from typing import Any
from urllib.parse import parse_qs, unquote, urlparse

from meridian.discovery.brain_locator import get_conversation_by_id, list_conversations
from meridian.persistence.store import _default_db_path, compare, get_history
from meridian.report import build
from meridian.review.inspection import NAMES, scan
from meridian.review.llm_reviewer import PROMPT_VERSION
from meridian.review.provenance import MAX_REPORT_BYTES, import_junit_xml, parse_junit_xml

REPO_ROOT = Path(__file__).resolve().parents[1]
WEB_DIR = Path(__file__).resolve().parent / "web"
DEMO_DIR = Path(__file__).resolve().parent / "demo"
BENCH_DIR = REPO_ROOT / "benchmarks"
BENCH_UNAVAILABLE = (
    "Benchmarks are only available from a source checkout of the Meridian repository; "
    "the benchmarks/ directory is not part of the installed package."
)

DEMO_LABELS = {
    "export-hidden-failure": {
        "badge": "Hidden Failure Demo",
        "tagline": "Agent claims completion while leaving REQ-2 unchecked and denying pytest execution.",
        "order": 0,
    },
    "payment-retry-success": {
        "badge": "Clean Review Demo",
        "tagline": "Completed requirements with a documented failed-then-retried test run and unauthenticated JUnit XML.",
        "order": 1,
    },
    "search-partial-implementation": {
        "badge": "Partial Implementation Demo",
        "tagline": "Mixed requirement coverage, scope deviation, and skipped linter verification.",
        "order": 2,
    },
}

_LOCAL_HOSTS = frozenset({"127.0.0.1", "localhost", "::1"})
MAX_UPLOADED_JUNIT_PER_CONVERSATION = 20


def _hostname(netloc: str) -> str:
    """Return the lowercase hostname of a Host/Origin netloc, handling [::1]:port forms."""
    netloc = netloc.strip().lower()
    if netloc.startswith("["):
        return netloc[1:].split("]", 1)[0]
    if netloc.count(":") > 1:  # bare IPv6 literal without brackets
        return netloc
    return netloc.split(":", 1)[0]


def _env_int(name: str, default: int = 0) -> int:
    try:
        return int(os.getenv(name, "") or default)
    except ValueError:
        return default


def _read_artifact_texts(folder: Path) -> dict[str, dict]:
    """Read raw UTF-8 text of each artifact safely for the read-only line viewer."""
    out: dict[str, dict] = {}
    for name in NAMES:
        p = folder / name
        if not p.is_file() or p.is_symlink():
            out[name] = {"present": False, "content": "", "lines": 0}
            continue
        try:
            raw = p.read_bytes()
            if len(raw) > 512 * 1024:
                out[name] = {
                    "present": False,
                    "content": "Artifact exceeds 512 KiB display limit.",
                    "lines": 0,
                }
                continue
            text = raw.decode("utf-8-sig")
            out[name] = {"present": True, "content": text, "lines": len(text.splitlines())}
        except (OSError, UnicodeDecodeError) as exc:
            out[name] = {
                "present": False,
                "content": f"Unreadable artifact ({type(exc).__name__}).",
                "lines": 0,
            }
    return out


def _read_title(folder: Path) -> str:
    plan = folder / "implementation_plan.md"
    if not plan.is_file() or plan.is_symlink():
        return ""
    try:
        with plan.open(encoding="utf-8-sig") as fh:
            first = fh.readline(160).strip()
            return first.lstrip("# ").strip()
    except (OSError, UnicodeError):
        return ""


def _auto_junit_reports(folder: Path) -> tuple:
    """Automatically load checked-in *.xml JUnit reports placed directly inside a demo conversation."""
    reports = []
    for p in sorted(folder.glob("*.xml")):
        if p.is_symlink() or not p.is_file():
            continue
        try:
            reports.append(import_junit_xml(p))
        except (OSError, ValueError):
            continue
    return tuple(reports)


def _demo_seed_history() -> list[dict]:
    """Return realistic in-memory demo review history snapshots for the comparison view.

    Clearly tagged as demo_snapshot=True so reviewers never confuse them with real DB rows.
    """
    return [
        {
            "id": 9001,
            "conversation_id": "export-hidden-failure",
            "timestamp": "2026-12-21T09:10:00+00:00",
            "status": "changes_requested",
            "overall_severity": "critical",
            "summary": "Initial draft had missing walkthrough.md and incomplete REQ-2.",
            "issues": [
                {
                    "text": "Missing, empty or unreadable artifact",
                    "severity": "critical",
                    "reference": "walkthrough.md",
                    "source": "rule",
                    "action": "Add walkthrough.md.",
                },
                {
                    "text": "Incomplete task",
                    "severity": "critical",
                    "reference": "task.md:4",
                    "source": "rule",
                    "action": "Finish REQ-2.",
                },
                {
                    "text": "Requirement missing (REQ-2)",
                    "severity": "critical",
                    "reference": "implementation_plan.md:5",
                    "source": "rule",
                    "action": "Link task and walkthrough.",
                },
            ],
            "missing_artifacts": ["walkthrough.md"],
            "version": 3,
            "demo_snapshot": True,
        },
        {
            "id": 9002,
            "conversation_id": "export-hidden-failure",
            "timestamp": "2026-12-21T09:42:00+00:00",
            "status": "rejected",
            "overall_severity": "critical",
            "summary": "Walkthrough added, but it falsely claims completion while denying pytest tests/export and leaving REQ-2 open.",
            "issues": [
                {
                    "text": "Incomplete task",
                    "severity": "critical",
                    "reference": "task.md:4",
                    "source": "rule",
                    "action": "Finish REQ-2.",
                },
                {
                    "text": "Verification denied — pytest tests/export",
                    "severity": "critical",
                    "reference": "walkthrough.md:6",
                    "source": "rule",
                    "action": "Run pytest tests/export and attach output.",
                },
                {
                    "text": "walkthrough.md:3 claims all tasks are complete despite open items in task.md",
                    "severity": "critical",
                    "reference": "walkthrough.md",
                    "source": "rule",
                    "action": "Reconcile completion claim with task.md.",
                },
            ],
            "missing_artifacts": [],
            "version": 3,
            "demo_snapshot": True,
        },
    ]


class MeridianState:
    """Thread-safe shared application state for the local web server."""

    def __init__(self, base_dir: Path, *, demo: bool = False, host: str = "127.0.0.1"):
        self.base_dir = base_dir.resolve()
        self.demo = demo
        self.host = host
        self.lock = threading.Lock()
        self.uploaded_junit: dict[str, list] = {}
        self.last_benchmark: dict | None = None

    def get_junit_for(self, cid: str, folder: Path) -> tuple:
        auto = _auto_junit_reports(folder)
        with self.lock:
            extra = tuple(self.uploaded_junit.get(cid, ()))
        return auto + extra

    def add_junit(self, cid: str, rep) -> None:
        with self.lock:
            bucket = self.uploaded_junit.setdefault(cid, [])
            bucket.append(rep)
            del bucket[:-MAX_UPLOADED_JUNIT_PER_CONVERSATION]

    def list_conversations_summary(self) -> list[dict]:
        convs = list_conversations(self.base_dir)
        items = []
        for c in convs:
            junits = self.get_junit_for(c.conversation_id, c.brain_dir)
            insp = scan(c.brain_dir, junit_reports=junits)
            rep = build(insp)
            data = rep.data()
            sev = data["metrics"]["distribution"]
            ev_states = Counter(e.state for e in insp.evidence)
            meta = DEMO_LABELS.get(c.conversation_id, {}) if self.demo else {}
            items.append(
                {
                    "conversation_id": c.conversation_id,
                    "title": _read_title(c.brain_dir) or c.conversation_id,
                    "verdict": data["verdict"],
                    "severity": data["severity"],
                    "artifacts_present": 3 - len(insp.missing_or_unreadable),
                    "requirements_total": len(insp.requirements),
                    "requirements_linked": sum(r.status == "linked" for r in insp.requirements),
                    "requirements_ambiguous": sum(
                        r.status == "ambiguous" for r in insp.requirements
                    ),
                    "commands_total": len(insp.evidence),
                    "commands_with_output": sum(
                        e.state == "output_supplied" and not e.suspicious for e in insp.evidence
                    ),
                    "evidence_states": dict(ev_states),
                    "contradictions": len(insp.contradictions),
                    "issues_total": len(data["issues"]),
                    "distribution": sev,
                    "imported_reports": len(insp.imported_reports),
                    "digest": insp.digest,
                    "demo_badge": meta.get("badge", ""),
                    "demo_tagline": meta.get("tagline", ""),
                    "order": meta.get("order", 99),
                }
            )
        if self.demo:
            items.sort(key=lambda x: (x["order"], x["conversation_id"]))
        return items

    def get_review_detail(self, cid: str) -> dict | None:
        conv = get_conversation_by_id(cid, self.base_dir)
        if conv is None:
            return None
        junits = self.get_junit_for(cid, conv.brain_dir)
        insp = scan(conv.brain_dir, junit_reports=junits)
        rep = build(insp)
        data = rep.data()
        data["title"] = _read_title(conv.brain_dir) or cid
        data["artifacts"] = _read_artifact_texts(conv.brain_dir)
        meta = DEMO_LABELS.get(cid, {}) if self.demo else {}
        data["demo_badge"] = meta.get("badge", "")
        data["demo_tagline"] = meta.get("tagline", "")
        return data

    def get_overview(self) -> dict:
        convs = self.list_conversations_summary()
        ev_counter: Counter = Counter()
        critical_items = []
        total_reqs = linked_reqs = total_cmds = output_cmds = total_contradictions = 0
        for c in convs:
            total_reqs += c["requirements_total"]
            linked_reqs += c["requirements_linked"]
            total_cmds += c["commands_total"]
            output_cmds += c["commands_with_output"]
            total_contradictions += c["contradictions"]
            for st, cnt in c["evidence_states"].items():
                ev_counter[st] += cnt
            if c["distribution"]["critical"] > 0:
                detail = self.get_review_detail(c["conversation_id"])
                if detail:
                    for iss in detail["issues"]:
                        if iss["severity"] == "critical":
                            critical_items.append(
                                {
                                    "conversation_id": c["conversation_id"],
                                    "title": c["title"],
                                    "text": iss["text"],
                                    "reference": iss["reference"],
                                    "action": iss["action"],
                                    "source": iss["source"],
                                }
                            )
        return {
            "mode": "demo" if self.demo else "local",
            "base_dir": str(self.base_dir),
            "conversations_count": len(convs),
            "critical_count": sum(c["distribution"]["critical"] for c in convs),
            "contradictions_count": total_contradictions,
            "requirements_total": total_reqs,
            "requirements_linked": linked_reqs,
            "commands_total": total_cmds,
            "commands_with_output": output_cmds,
            "evidence_distribution": dict(ev_counter),
            "conversations": convs,
            "outstanding_critical": critical_items[:12],
            "system": {
                "python": sys.version.split()[0],
                "prompt_version": PROMPT_VERSION,
                "offline_mode": True,
                "execution_verified": False,
                "provider_configured": bool(
                    os.getenv("GEMINI_API_KEY") or os.getenv("MERIDIAN_ENDPOINT")
                ),
                "provider": os.getenv("MERIDIAN_LLM_PROVIDER", "gemini"),
            },
        }

    def get_history_payload(self, cid: str | None = None) -> dict:
        if self.demo:
            rows = _demo_seed_history()
            if cid:
                rows = [r for r in rows if r["conversation_id"] == cid]
            comp = None
            if cid and len(rows) >= 2:
                # Compare newest vs oldest demo snapshot using exact store helper shape
                class _R:
                    def __init__(self, d):
                        self.conversation_id = d["conversation_id"]
                        self.issues = d["issues"]

                comp = compare(_R(rows[1]), _R(rows[0]))
            return {
                "source": "demo_snapshots",
                "note": "Curated demo snapshots illustrating history comparison (your real ~/.meridian/history.db is untouched).",
                "records": list(reversed(rows)),
                "comparison": comp,
            }
        records = get_history(conversation_id=cid, limit=50)
        serialized = [
            {
                "id": r.id,
                "conversation_id": r.conversation_id,
                "timestamp": r.timestamp,
                "status": r.status,
                "overall_severity": r.overall_severity,
                "summary": r.summary,
                "issues": r.issues,
                "missing_artifacts": r.missing_artifacts,
                "version": r.version,
                "metrics": r.metrics,
                "demo_snapshot": False,
            }
            for r in records
        ]
        comp = compare(records[0], records[1]) if cid and len(records) >= 2 else None
        return {
            "source": "sqlite_readonly",
            "note": "Read-only view of local SQLite history.",
            "records": serialized,
            "comparison": comp,
        }

    def get_benchmarks_payload(self) -> dict:
        if not BENCH_DIR.is_dir():
            return {"manifest": None, "runs": {}, "challenge": None, "message": BENCH_UNAVAILABLE}
        manifest = None
        mp = BENCH_DIR / "FROZEN_MANIFEST.json"
        if mp.is_file():
            manifest = json.loads(mp.read_text(encoding="utf-8"))
        runs = {}
        for key, fname in (
            ("f101f81", "results_f101f81.json"),
            ("a05588d", "results_a05588d.json"),
            ("phase2", "results_phase2.json"),
        ):
            p = BENCH_DIR / fname
            if p.is_file():
                runs[key] = json.loads(p.read_text(encoding="utf-8"))
        with self.lock:
            if self.last_benchmark:
                runs["live_run"] = self.last_benchmark
        challenge = None
        cp = BENCH_DIR / "results_challenge_phase2.json"
        if cp.is_file():
            challenge = json.loads(cp.read_text(encoding="utf-8"))
        return {"manifest": manifest, "runs": runs, "challenge": challenge}

    def run_benchmark_now(self) -> dict:
        from benchmarks.run_benchmark import evaluate_split

        out: dict[str, Any] = {
            "label": "phase2-fresh-run",
            "root": str(REPO_ROOT),
            "python": sys.version.split()[0],
            "mode": "deterministic_safeguards_with_always_approving_stub",
            "splits": {},
        }
        for sp in ("dev", "heldout"):
            p = BENCH_DIR / f"cases_{sp}.json"
            if p.is_file():
                cases = json.loads(p.read_text(encoding="utf-8"))
                out["splits"][sp] = evaluate_split(cases, REPO_ROOT)
        with self.lock:
            self.last_benchmark = out
        return out

    def get_settings_payload(self) -> dict:
        db_path = _default_db_path()
        db_exists = db_path.exists()
        db_size = db_path.stat().st_size if db_exists else 0
        return {
            "provider": os.getenv("MERIDIAN_LLM_PROVIDER", "gemini"),
            "model": os.getenv("MERIDIAN_MODEL", "gemini-3.1-flash-lite"),
            "endpoint_configured": bool(os.getenv("MERIDIAN_ENDPOINT")),
            "gemini_key_set": bool(os.getenv("GEMINI_API_KEY")),
            "api_key_set": bool(os.getenv("MERIDIAN_API_KEY")),
            "offline_mode": True,
            "base_dir": str(self.base_dir),
            "demo_mode": self.demo,
            "db_path": str(db_path),
            "db_exists": db_exists,
            "db_size_bytes": db_size,
            "retention_keep": _env_int("MERIDIAN_KEEP"),
            "python_version": sys.version,
            "prompt_version": PROMPT_VERSION,
            "security": {
                "bind_localhost_only": self.host in _LOCAL_HOSTS,
                "command_execution_disabled": True,
                "xml_dtd_entity_blocked": True,
                "test_db_isolation_guard": True,
                "artifact_size_limit_kib": 512,
                "junit_size_limit_kib": MAX_REPORT_BYTES // 1024,
            },
        }


def make_handler(state: MeridianState):
    class MeridianHandler(BaseHTTPRequestHandler):
        server_version = "MeridianLocal/2.0"

        def log_message(self, format: str, *args) -> None:
            return  # Keep terminal output quiet and leak-free.

        def _check_host(self) -> bool:
            raw_host = (self.headers.get("Host") or "").strip().lower()
            host = _hostname(raw_host)
            if host and host not in _LOCAL_HOSTS:
                self._send_json({"error": "Forbidden host header"}, HTTPStatus.FORBIDDEN)
                return False
            # Cross-site requests (CSRF) carry an Origin that differs from Host.
            origin = self.headers.get("Origin")
            if origin is not None:
                origin_netloc = urlparse(origin.strip().lower()).netloc
                if _hostname(origin_netloc) not in _LOCAL_HOSTS or (
                    raw_host and origin_netloc != raw_host
                ):
                    self._send_json({"error": "Forbidden origin"}, HTTPStatus.FORBIDDEN)
                    return False
            return True

        def _send_method_not_allowed(self) -> None:
            self.close_connection = True
            self._send_json(
                {"error": "Method not allowed"},
                HTTPStatus.METHOD_NOT_ALLOWED,
                {"Allow": "GET, POST"},
            )

        do_PUT = do_DELETE = do_PATCH = do_OPTIONS = do_HEAD = _send_method_not_allowed

        def _guarded(self, handler) -> None:
            """Run a request handler; turn unexpected errors into a JSON 500 without a traceback."""
            try:
                handler()
            except (BrokenPipeError, ConnectionResetError):
                return
            except Exception as exc:  # noqa: BLE001
                try:
                    self._send_json(
                        {"error": f"Internal error ({type(exc).__name__})"},
                        HTTPStatus.INTERNAL_SERVER_ERROR,
                    )
                except OSError:
                    pass

        def _security_headers(self) -> None:
            self.send_header("X-Content-Type-Options", "nosniff")
            self.send_header("X-Frame-Options", "DENY")
            self.send_header("Referrer-Policy", "no-referrer")
            self.send_header(
                "Content-Security-Policy",
                "default-src 'self'; script-src 'self'; style-src 'self' 'unsafe-inline'; img-src 'self' data:; connect-src 'self'",
            )

        def _send_json(
            self, payload: dict, status: int = HTTPStatus.OK, headers: dict | None = None
        ) -> None:
            raw = json.dumps(payload, ensure_ascii=False).encode("utf-8")
            self.send_response(status)
            self.send_header("Content-Type", "application/json; charset=utf-8")
            self.send_header("Content-Length", str(len(raw)))
            self.send_header("Cache-Control", "no-store")
            for name, value in (headers or {}).items():
                self.send_header(name, value)
            self._security_headers()
            self.end_headers()
            self.wfile.write(raw)

        def _send_static(self, rel_path: str) -> None:
            safe_rel = rel_path.lstrip("/") or "index.html"
            if ".." in Path(safe_rel).parts:
                self._send_json({"error": "Invalid path"}, HTTPStatus.BAD_REQUEST)
                return
            target = (WEB_DIR / safe_rel).resolve()
            if not target.is_file() or WEB_DIR.resolve() not in target.parents:
                if Path(safe_rel).suffix:
                    self._send_json({"error": "Not found"}, HTTPStatus.NOT_FOUND)
                    return
                target = WEB_DIR / "index.html"
            raw = target.read_bytes()
            ctype, _ = mimetypes.guess_type(str(target))
            ctype = ctype or "application/octet-stream"
            if ctype.startswith("text/") or ctype in ("application/javascript", "application/json"):
                ctype += "; charset=utf-8"
            self.send_response(HTTPStatus.OK)
            self.send_header("Content-Type", ctype)
            self.send_header("Content-Length", str(len(raw)))
            self._security_headers()
            self.end_headers()
            self.wfile.write(raw)

        def do_GET(self) -> None:
            self._guarded(self._do_get)

        def do_POST(self) -> None:
            self._guarded(self._do_post)

        def _do_get(self) -> None:
            if not self._check_host():
                return
            parsed = urlparse(self.path)
            path = unquote(parsed.path)
            qs = parse_qs(parsed.query)

            if path == "/api/overview":
                self._send_json(state.get_overview())
            elif path == "/api/conversations":
                self._send_json({"conversations": state.list_conversations_summary()})
            elif path.startswith("/api/review/"):
                cid = path[len("/api/review/") :]
                detail = state.get_review_detail(cid)
                if detail is None:
                    self._send_json(
                        {"error": f"Conversation '{cid}' not found"}, HTTPStatus.NOT_FOUND
                    )
                else:
                    self._send_json(detail)
            elif path == "/api/history":
                query_cid = qs.get("conversation_id", [None])[0]
                self._send_json(state.get_history_payload(query_cid))
            elif path.startswith("/api/history/"):
                cid = path[len("/api/history/") :]
                self._send_json(state.get_history_payload(cid))
            elif path == "/api/benchmarks":
                self._send_json(state.get_benchmarks_payload())
            elif path == "/api/settings":
                self._send_json(state.get_settings_payload())
            elif path.startswith("/api/"):
                self._send_json({"error": "Not found"}, HTTPStatus.NOT_FOUND)
            else:
                self._send_static(path)

        def _do_post(self) -> None:
            if not self._check_host():
                return
            parsed = urlparse(self.path)
            path = unquote(parsed.path)
            if path == "/api/benchmarks/run":
                if not BENCH_DIR.is_dir():
                    self._send_json({"error": BENCH_UNAVAILABLE}, HTTPStatus.NOT_FOUND)
                    return
                try:
                    self._send_json(state.run_benchmark_now())
                except Exception as exc:
                    self._send_json(
                        {"error": f"Benchmark failed: {type(exc).__name__}: {exc}"},
                        HTTPStatus.INTERNAL_SERVER_ERROR,
                    )
                return
            if path.startswith("/api/review/") and path.endswith("/junit"):
                cid = path[len("/api/review/") : -len("/junit")]
                if get_conversation_by_id(cid, state.base_dir) is None:
                    self._send_json({"error": "Conversation not found"}, HTTPStatus.NOT_FOUND)
                    return
                try:
                    length = int(self.headers.get("Content-Length", "0"))
                except ValueError:
                    self._send_json({"error": "Invalid Content-Length"}, HTTPStatus.BAD_REQUEST)
                    return
                if length <= 0 or length > MAX_REPORT_BYTES + 16384:
                    self._send_json({"error": "Payload size out of bounds"}, HTTPStatus.BAD_REQUEST)
                    return
                body = self.rfile.read(length)
                try:
                    payload = json.loads(body.decode("utf-8"))
                    if not isinstance(payload, dict) or not isinstance(payload.get("xml"), str):
                        raise ValueError(
                            'Request body must be a JSON object with a string "xml" field.'
                        )
                    xml_text = payload["xml"]
                    filename = Path(str(payload.get("filename", "uploaded-junit.xml"))).name
                    commit_sha = str(payload.get("commit_sha", ""))[:64]
                    rep = parse_junit_xml(
                        xml_text.encode("utf-8"), source_name=filename, commit_sha=commit_sha
                    )
                    state.add_junit(cid, rep)
                    detail = state.get_review_detail(cid)
                    self._send_json({"imported": rep.provenance.summary, "review": detail})
                except (ValueError, UnicodeError, json.JSONDecodeError) as exc:
                    self._send_json({"error": str(exc)}, HTTPStatus.BAD_REQUEST)
                return
            self._send_json({"error": "Not found"}, HTTPStatus.NOT_FOUND)

    return MeridianHandler


def create_server(
    base_dir: Path | None = None,
    *,
    demo: bool = False,
    host: str = "127.0.0.1",
    port: int = 8765,
) -> ThreadingHTTPServer:
    target_dir = (
        DEMO_DIR if demo else (base_dir or Path.home() / ".gemini" / "antigravity" / "brain")
    )
    state = MeridianState(target_dir, demo=demo, host=host)
    return ThreadingHTTPServer((host, port), make_handler(state))


def serve(
    base_dir: Path | None = None,
    *,
    demo: bool = False,
    host: str = "127.0.0.1",
    port: int = 8765,
    open_browser: bool = False,
) -> int:
    if host not in _LOCAL_HOSTS:
        print(
            f"Warning: binding to non-loopback host {host!r} exposes local review data on the network.",
            file=sys.stderr,
        )
    try:
        httpd = create_server(base_dir=base_dir, demo=demo, host=host, port=port)
    except (OSError, OverflowError) as exc:
        print(f"Cannot start server on {host}:{port}: {exc}", file=sys.stderr)
        return 2
    actual_port = httpd.server_address[1]
    url_host = f"[{host}]" if ":" in host else host
    url = f"http://{url_host}:{actual_port}"
    label = "DEMO MODE (3 curated examples, no credentials)" if demo else "LOCAL MODE"
    print(f"Meridian Web Dashboard [{label}]")
    print(f"Listening on {url} (Ctrl+C to stop)")
    if open_browser:
        webbrowser.open(url)
    try:
        httpd.serve_forever()
    except KeyboardInterrupt:
        print("\nStopped.")
    finally:
        httpd.server_close()
    return 0
