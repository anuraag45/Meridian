"""Explicit evidence provenance and safe JUnit XML test report import.

Security invariants:
- Never execute any command from reviewed artifacts or imported files.
- Reject XML DTD/ENTITY declarations before parsing to prevent XXE / entity expansion.
- An imported file alone NEVER establishes authenticity (authenticated=False,
  execution_verified=False). Only an authenticated external CI adapter could do so.
"""

from __future__ import annotations

import dataclasses
import hashlib
import math
import re
import xml.etree.ElementTree as ET
from datetime import datetime, timezone
from pathlib import Path
from typing import Literal

SourceType = Literal[
    "agent_statement",
    "user_transcript",
    "imported_test_report",
    "authenticated_ci",
]

MAX_REPORT_BYTES = 2 * 1024 * 1024  # 2 MiB hard limit for imported XML reports

_FORBIDDEN_XML_RE = re.compile(rb"<!(?:DOCTYPE|ENTITY)\b", re.I)


@dataclasses.dataclass
class ProvenanceRecord:
    """Explicit provenance record for any artifact or evidence input."""

    source_type: SourceType
    source_name: str
    source_uri: str = ""
    commit_sha: str = ""
    timestamp: str = ""
    sha256: str = ""
    authenticated: bool = False
    execution_verified: bool = False
    notes: str = ""
    summary: dict = dataclasses.field(default_factory=dict)


@dataclasses.dataclass
class JUnitImport:
    """Structured summary of an imported JUnit XML test report (unauthenticated)."""

    provenance: ProvenanceRecord
    tests: int = 0
    failures: int = 0
    errors: int = 0
    skipped: int = 0
    time_seconds: float = 0.0
    suites: list[str] = dataclasses.field(default_factory=list)
    failed_cases: list[str] = dataclasses.field(default_factory=list)

    @property
    def passed(self) -> int:
        return max(0, self.tests - self.failures - self.errors - self.skipped)

    @property
    def ok(self) -> bool:
        return self.tests > 0 and self.failures == 0 and self.errors == 0


def provenance_for_artifact(name: str, sha256_hex: str, commit_sha: str = "") -> ProvenanceRecord:
    return ProvenanceRecord(
        source_type="agent_statement",
        source_name=name,
        commit_sha=commit_sha,
        timestamp=datetime.now(timezone.utc).isoformat(),
        sha256=sha256_hex,
        authenticated=False,
        execution_verified=False,
        notes="Text artifact generated or modified by an agent; treat claims as unverified.",
    )


def provenance_for_user_transcript(name: str, raw: bytes, commit_sha: str = "") -> ProvenanceRecord:
    return ProvenanceRecord(
        source_type="user_transcript",
        source_name=name,
        commit_sha=commit_sha,
        timestamp=datetime.now(timezone.utc).isoformat(),
        sha256=hashlib.sha256(raw).hexdigest(),
        authenticated=False,
        execution_verified=False,
        notes="User-supplied terminal transcript; integrity hashed locally, authenticity unverified.",
    )


def _seconds(value: str | None) -> float:
    """Parse a JUnit duration; nan, infinity, negatives and junk count as 0 (they break JSON consumers)."""
    try:
        number = float(value or 0)
    except ValueError:
        return 0.0
    return number if math.isfinite(number) and number > 0 else 0.0


def parse_junit_xml(
    raw: bytes, *, source_name: str = "junit.xml", commit_sha: str = ""
) -> JUnitImport:
    """Safely parse JUnit XML bytes into an unauthenticated :class:`JUnitImport`."""
    if len(raw) > MAX_REPORT_BYTES:
        raise ValueError(f"JUnit XML exceeds {MAX_REPORT_BYTES} bytes limit.")
    # Dropping NUL bytes exposes declarations hidden in UTF-16/UTF-32 encoded documents.
    if _FORBIDDEN_XML_RE.search(raw) or _FORBIDDEN_XML_RE.search(raw.replace(b"\x00", b"")):
        raise ValueError("Rejected XML containing DOCTYPE or ENTITY declaration.")
    try:
        root = ET.fromstring(raw)
    except ET.ParseError as exc:
        raise ValueError(f"Malformed JUnit XML: {exc}") from exc
    except (LookupError, UnicodeError) as exc:  # unknown or invalid declared encoding
        raise ValueError(f"Malformed JUnit XML: {exc}") from exc

    tag = root.tag.split("}")[-1].lower()
    if tag == "testsuites":
        suite_els = [el for el in root if el.tag.split("}")[-1].lower() == "testsuite"]
    elif tag == "testsuite":
        suite_els = [root]
    else:
        raise ValueError(f"Unexpected JUnit root element: {root.tag!r}")

    tests = failures = errors = skipped = 0
    total_time = 0.0
    suites: list[str] = []
    failed_cases: list[str] = []
    xml_timestamp = root.attrib.get("timestamp", "")

    for suite in suite_els:
        suites.append(suite.attrib.get("name", "unnamed"))
        if not xml_timestamp:
            xml_timestamp = suite.attrib.get("timestamp", "")
        case_els = [el for el in suite.iter() if el.tag.split("}")[-1].lower() == "testcase"]
        # Prefer counting actual <testcase> elements when present; fall back to attributes.
        if case_els:
            for tc in case_els:
                tests += 1
                total_time += _seconds(tc.attrib.get("time"))
                child_tags = {ch.tag.split("}")[-1].lower() for ch in tc}
                cname = (
                    f"{tc.attrib.get('classname', '')}.{tc.attrib.get('name', 'unnamed')}".strip(
                        "."
                    )
                )
                if "failure" in child_tags:
                    failures += 1
                    failed_cases.append(cname)
                elif "error" in child_tags:
                    errors += 1
                    failed_cases.append(cname)
                elif "skipped" in child_tags:
                    skipped += 1
        else:
            for attr, target in (
                ("tests", "tests"),
                ("failures", "failures"),
                ("errors", "errors"),
                ("skipped", "skipped"),
            ):
                try:
                    val = max(0, int(suite.attrib.get(attr, "0") or 0))
                except ValueError:
                    val = 0
                if target == "tests":
                    tests += val
                elif target == "failures":
                    failures += val
                elif target == "errors":
                    errors += val
                else:
                    skipped += val
            total_time += _seconds(suite.attrib.get("time"))

    total_time = total_time if math.isfinite(total_time) else 0.0
    sha = hashlib.sha256(raw).hexdigest()
    passed = max(0, tests - failures - errors - skipped)
    prov = ProvenanceRecord(
        source_type="imported_test_report",
        source_name=source_name,
        commit_sha=commit_sha,
        timestamp=xml_timestamp or datetime.now(timezone.utc).isoformat(),
        sha256=sha,
        authenticated=False,
        execution_verified=False,
        notes=(
            "Imported JUnit XML report. File import alone does NOT prove authenticity "
            "or that these tests ran against the reviewed commit."
        ),
        summary={
            "format": "junit_xml",
            "tests": tests,
            "passed": passed,
            "failures": failures,
            "errors": errors,
            "skipped": skipped,
            "time_seconds": round(total_time, 3),
        },
    )
    return JUnitImport(
        provenance=prov,
        tests=tests,
        failures=failures,
        errors=errors,
        skipped=skipped,
        time_seconds=round(total_time, 3),
        suites=suites[:50],
        failed_cases=failed_cases[:50],
    )


def import_junit_xml(path: Path, *, commit_sha: str = "") -> JUnitImport:
    """Read a local JUnit XML file safely without executing anything."""
    if path.is_symlink() or not path.is_file():
        raise FileNotFoundError(f"JUnit report not found or is a symlink: {path}")
    with path.open("rb") as fh:
        raw = fh.read(MAX_REPORT_BYTES + 1)
    return parse_junit_xml(raw, source_name=path.name, commit_sha=commit_sha)
