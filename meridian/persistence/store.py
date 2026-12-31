"""
meridian/persistence/store.py
------------------------------
Persist every review verdict to a local SQLite database so history can be
queried later.

This module is designed to be **completely failure-tolerant**: a database
error will never cause a review to fail.  All public functions swallow
exceptions with a stderr warning rather than raising.

Public API
----------
- :class:`ReviewRecord`   — one row from the ``reviews`` table.
- :func:`save_review`     — insert a verdict into the database.
- :func:`get_history`     — query past verdicts.

Default database location
--------------------------
``~/.meridian/history.db`` — created (including parent directory) on first
use.  Override with the *db_path* parameter on either public function.
"""

from __future__ import annotations

import dataclasses
import json
import os
import re
import sqlite3
import sys
from contextlib import closing
from datetime import datetime, timezone
from pathlib import Path
from typing import TYPE_CHECKING

if TYPE_CHECKING:
    from meridian.review.llm_reviewer import Verdict


# ---------------------------------------------------------------------------
# Default location — mirrors brain_locator._default_base_dir() pattern
# ---------------------------------------------------------------------------


def _default_db_path() -> Path:
    """Return the default path to the SQLite history database."""
    env_db = os.getenv("MERIDIAN_DB")
    if env_db:
        return Path(env_db)
    return Path.home() / ".meridian" / "history.db"


def _guard_test_isolation(path: Path) -> None:
    """Prevent accidental test writes to the user's real default database."""
    if os.getenv("PYTEST_CURRENT_TEST"):
        real_default = (Path.home() / ".meridian" / "history.db").resolve()
        try:
            if path.resolve() == real_default:
                raise RuntimeError(
                    "Refusing to access real ~/.meridian/history.db during pytest. "
                    "Set MERIDIAN_DB or pass an explicit temporary db_path."
                )
        except OSError:
            pass


# ---------------------------------------------------------------------------
# Data model
# ---------------------------------------------------------------------------


@dataclasses.dataclass
class ReviewRecord:
    """
    One persisted review result.

    Attributes
    ----------
    id:
        Auto-increment primary key assigned by SQLite.
    conversation_id:
        The Antigravity conversation UUID this verdict belongs to.
    timestamp:
        ISO 8601 UTC timestamp string (e.g. ``"2024-07-06T10:00:00+00:00"``).
    status:
        One of ``"approved"``, ``"changes_requested"``, or ``"rejected"``.
    summary:
        Human-readable verdict summary from the LLM.
    issues:
        List of specific issues raised by the LLM, where each issue is represented
        as a plain dict with 'text' and 'severity' keys (to avoid circular
        imports from llm_reviewer).
    missing_artifacts:
        List of artifact names that were absent when the review ran
        (e.g. ``["walkthrough.md"]``).
    overall_severity:
        Determined overall severity of the review.
    """

    id: int
    conversation_id: str
    timestamp: str
    status: str
    summary: str
    issues: list[dict]
    missing_artifacts: list[str]
    overall_severity: str
    fingerprints: dict = dataclasses.field(default_factory=dict)
    version: int = 1
    metrics: dict = dataclasses.field(default_factory=dict)
    provenance: list[dict] = dataclasses.field(default_factory=list)


# ---------------------------------------------------------------------------
# Internal helpers
# ---------------------------------------------------------------------------

_CREATE_TABLE_SQL = """
CREATE TABLE IF NOT EXISTS reviews (
    id                INTEGER PRIMARY KEY AUTOINCREMENT,
    conversation_id   TEXT NOT NULL,
    timestamp         TEXT NOT NULL,
    status            TEXT NOT NULL,
    summary           TEXT NOT NULL,
    issues            TEXT NOT NULL,
    missing_artifacts TEXT NOT NULL,
    overall_severity  TEXT NOT NULL
)
"""

SCHEMA_VERSION = 3

_INSERT_SQL = """
INSERT INTO reviews (conversation_id, timestamp, status, summary, issues, missing_artifacts, overall_severity, fingerprints, version, metrics, provenance)
VALUES (?, ?, ?, ?, ?, ?, ?, ?, 3, ?, ?)
"""


def _ensure_db(db_path: Path) -> sqlite3.Connection:
    """
    Open (or create) the SQLite database at *db_path* and ensure the
    ``reviews`` table exists.  Raises on any OS/SQLite error — callers
    are responsible for catching.
    """
    db_path.parent.mkdir(parents=True, exist_ok=True)
    conn = sqlite3.connect(db_path)
    try:
        with conn:
            conn.execute("BEGIN IMMEDIATE")
            conn.execute(_CREATE_TABLE_SQL)
            columns = {row[1] for row in conn.execute("PRAGMA table_info(reviews)")}
            for name, definition in {
                "overall_severity": "TEXT DEFAULT 'moderate'",
                "fingerprints": "TEXT DEFAULT '{}'",
                "version": "INTEGER DEFAULT 1",
                "metrics": "TEXT DEFAULT '{}'",
                "provenance": "TEXT DEFAULT '[]'",
            }.items():
                if name not in columns:
                    conn.execute(f"ALTER TABLE reviews ADD COLUMN {name} {definition}")
            conn.execute(
                "CREATE INDEX IF NOT EXISTS conversation_time ON reviews(conversation_id,timestamp DESC,id DESC)"
            )
            conn.execute(f"PRAGMA user_version = {SCHEMA_VERSION}")
        return conn
    except Exception:
        conn.close()
        raise


def redact(value: str) -> str:
    """Redact common credential/secret patterns from persisted text and logs."""
    if not isinstance(value, str):
        value = str(value)
    # JSON / YAML quoted key-value secrets: "api_key": "...", 'token': '...'
    value = re.sub(
        r"""(?i)(["']?(?:api[_-]?key|access[_-]?token|auth[_-]?token|token|password|passwd|secret|client[_-]?secret)["']?\s*[:=]\s*)(["'])([^"']+)\2""",
        r"\1\2[redacted]\2",
        value,
    )
    # Unquoted key-value and Bearer header values
    value = re.sub(
        r"(?i)(bearer\s+|(?:api[_-]?key|token|password|passwd|secret|authorization)\s*[:=]\s*)([^\s,;\"']+)",
        r"\1[redacted]",
        value,
    )
    # Well-known token prefixes: Google, OpenAI/Anthropic, GitHub, AWS, Slack, JWT
    return re.sub(
        r"(?:AIza[\w-]{25,}|sk-ant-[\w-]{15,}|sk-[\w-]{15,}|ghp_\w{20,}|github_pat_\w{20,}|AKIA[0-9A-Z]{16}|xox[baprs]-[\w-]{10,}|eyJ[\w-]{10,}\.eyJ[\w-]{10,}\.[\w-]{10,})",
        "[redacted]",
        value,
    )


def _row_to_record(row: tuple) -> ReviewRecord | None:
    """Convert a raw SQLite row tuple to a :class:`ReviewRecord`."""
    if len(row) == 12:
        (
            rid,
            conv_id,
            ts,
            status,
            summary,
            issues_json,
            missing_json,
            overall_sev,
            hashes,
            version,
            metrics,
            provenance_json,
        ) = row
    else:
        (
            rid,
            conv_id,
            ts,
            status,
            summary,
            issues_json,
            missing_json,
            overall_sev,
            hashes,
            version,
            metrics,
        ) = row
        provenance_json = "[]"
    try:
        issues = json.loads(issues_json)
        missing_artifacts = json.loads(missing_json)
        hashes = json.loads(hashes)
        metrics = json.loads(metrics)
        provenance = json.loads(provenance_json or "[]")
        if (
            not isinstance(issues, list)
            or not isinstance(missing_artifacts, list)
            or not isinstance(metrics, dict)
            or not isinstance(hashes, dict)
            or not isinstance(provenance, list)
        ):
            raise ValueError("Unexpected history shape")
        issues = [{"text": i, "severity": "moderate"} if isinstance(i, str) else i for i in issues]
        if any(not isinstance(i, dict) or not isinstance(i.get("text"), str) for i in issues):
            raise ValueError("Invalid issue")
    except (ValueError, TypeError) as exc:
        print(
            f"Warning: skipping corrupted history record id={rid}: {exc}",
            file=sys.stderr,
        )
        return None

    return ReviewRecord(
        id=rid,
        conversation_id=conv_id,
        timestamp=ts,
        status=status,
        summary=summary,
        issues=issues,
        missing_artifacts=missing_artifacts,
        overall_severity=overall_sev,
        fingerprints=hashes,
        version=version,
        metrics=metrics,
        provenance=provenance,
    )


# ---------------------------------------------------------------------------
# Public API
# ---------------------------------------------------------------------------


def save_review(
    conversation_id: str,
    verdict: Verdict,
    missing_artifacts: list[str],
    db_path: Path | None = None,
    provenance: list[dict] | None = None,
) -> None:
    """
    Persist *verdict* for *conversation_id* to the SQLite database.

    This function **never raises**.  If any error occurs (filesystem,
    SQLite, encoding, …) it prints a warning to stderr and returns
    normally, so the caller's control flow is unaffected.

    Parameters
    ----------
    conversation_id:
        The Antigravity conversation UUID.
    verdict:
        The :class:`~meridian.review.llm_reviewer.Verdict` to save.
    missing_artifacts:
        List of artifact names that were absent during the review.
    db_path:
        Override the default database path.  Defaults to
        ``~/.meridian/history.db``.
    """
    try:
        path = db_path if db_path is not None else _default_db_path()
        _guard_test_isolation(path)
        timestamp = datetime.now(timezone.utc).isoformat()
        conn = _ensure_db(path)
        with closing(conn), conn:
            conn.execute(
                _INSERT_SQL,
                (
                    conversation_id,
                    timestamp,
                    verdict.status,
                    redact(verdict.summary),
                    json.dumps(
                        [
                            {
                                "text": redact(i.text),
                                "severity": i.severity,
                                **(
                                    {"reference": redact(i.reference)}
                                    if getattr(i, "reference", None)
                                    else {}
                                ),
                                **(
                                    {"source": i.source}
                                    if getattr(i, "source", None)
                                    and (getattr(i, "reference", None) or i.source != "model")
                                    else {}
                                ),
                                **(
                                    {"action": redact(i.action)}
                                    if getattr(i, "action", None)
                                    else {}
                                ),
                            }
                            for i in verdict.issues
                        ]
                    ),
                    json.dumps(missing_artifacts),
                    verdict.overall_severity,
                    json.dumps(getattr(verdict, "fingerprints", {})),
                    json.dumps(getattr(verdict, "metrics", {})),
                    json.dumps(provenance or []),
                ),
            )
            try:
                keep = int(os.getenv("MERIDIAN_KEEP", "0") or 0)
            except ValueError:
                keep = 0  # An invalid retention setting must never discard the review being saved.
            if keep > 0:
                conn.execute(
                    "DELETE FROM reviews WHERE conversation_id=? AND id NOT IN (SELECT id FROM reviews WHERE conversation_id=? ORDER BY timestamp DESC,id DESC LIMIT ?)",
                    (conversation_id, conversation_id, keep),
                )
    except Exception as exc:  # noqa: BLE001
        print(
            f"Warning: could not save review to history: {exc}",
            file=sys.stderr,
        )


def get_history(
    conversation_id: str | None = None,
    limit: int | None = None,
    db_path: Path | None = None,
    search: str = "",
) -> list[ReviewRecord]:
    """
    Query past review verdicts from the SQLite database.

    This function **never raises**.  If the database or its table does
    not exist yet (normal on first run) or any other error occurs, it
    returns an empty list and may print a warning to stderr.

    Parameters
    ----------
    conversation_id:
        When given, restrict results to this conversation.  When
        ``None``, all conversations are included.
    limit:
        Maximum number of records to return.  ``None`` means unlimited.
    db_path:
        Override the default database path.  Defaults to
        ``~/.meridian/history.db``.

    Returns
    -------
    list[ReviewRecord]
        Records ordered by timestamp descending (most recent first).
        Returns ``[]`` when there is no history yet — this is not an
        error condition.
    """
    try:
        path = db_path if db_path is not None else _default_db_path()
        _guard_test_isolation(path)

        # If the database file doesn't exist yet, there's no history.
        if not path.exists():
            return []

        # Read-only connection: never runs a write transaction or modifies an existing DB when querying history.
        conn = sqlite3.connect(f"{path.resolve().as_uri()}?mode=ro", uri=True)
        try:
            columns = {row[1] for row in conn.execute("PRAGMA table_info(reviews)")}
            if not columns:
                return []
            select_cols = [
                "id",
                "conversation_id",
                "timestamp",
                "status",
                "summary",
                "issues",
                "missing_artifacts",
                "overall_severity"
                if "overall_severity" in columns
                else "'moderate' AS overall_severity",
                "fingerprints" if "fingerprints" in columns else "'{}' AS fingerprints",
                "version" if "version" in columns else "1 AS version",
                "metrics" if "metrics" in columns else "'{}' AS metrics",
                "provenance" if "provenance" in columns else "'[]' AS provenance",
            ]
            sql = f"SELECT {', '.join(select_cols)} FROM reviews"
            params: list[object] = []

            if conversation_id is not None:
                sql += " WHERE conversation_id = ?"
                params.append(conversation_id)

            if search:
                sql += (
                    " AND " if params else " WHERE "
                ) + "instr(lower(conversation_id || summary || issues),lower(?))>0"
                params.append(search)
            sql += " ORDER BY timestamp DESC, id DESC"

            if limit is not None:
                sql += " LIMIT ?"
                params.append(limit)

            cursor = conn.execute(sql, params)
            rows = cursor.fetchall()
        finally:
            conn.close()

        return [r for r in (_row_to_record(row) for row in rows) if r is not None]

    except Exception as exc:  # noqa: BLE001
        print(
            f"Warning: could not read review history: {exc}",
            file=sys.stderr,
        )
        return []


def compare(new, old):
    if new.conversation_id != old.conversation_id:
        raise ValueError("Select reviews from the same conversation")

    def keys(review):
        return {
            " ".join(item["text"].casefold().split()) + " @ " + str(item.get("reference") or "")
            for item in review.issues
        }

    a, b = keys(new), keys(old)
    return {"new": sorted(a - b), "resolved": sorted(b - a), "recurring": sorted(a & b)}
