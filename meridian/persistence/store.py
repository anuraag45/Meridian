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
import sqlite3
import sys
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
    return Path.home() / ".meridian" / "history.db"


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
        List of specific issues raised by the LLM.
    missing_artifacts:
        List of artifact names that were absent when the review ran
        (e.g. ``["walkthrough.md"]``).
    """

    id: int
    conversation_id: str
    timestamp: str
    status: str
    summary: str
    issues: list[str]
    missing_artifacts: list[str]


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
    missing_artifacts TEXT NOT NULL
)
"""

_INSERT_SQL = """
INSERT INTO reviews (conversation_id, timestamp, status, summary, issues, missing_artifacts)
VALUES (?, ?, ?, ?, ?, ?)
"""


def _ensure_db(db_path: Path) -> sqlite3.Connection:
    """
    Open (or create) the SQLite database at *db_path* and ensure the
    ``reviews`` table exists.  Raises on any OS/SQLite error — callers
    are responsible for catching.
    """
    db_path.parent.mkdir(parents=True, exist_ok=True)
    conn = sqlite3.connect(db_path)
    conn.execute(_CREATE_TABLE_SQL)
    conn.commit()
    return conn


def _row_to_record(row: tuple) -> ReviewRecord:
    """Convert a raw SQLite row tuple to a :class:`ReviewRecord`."""
    rid, conv_id, ts, status, summary, issues_json, missing_json = row
    return ReviewRecord(
        id=rid,
        conversation_id=conv_id,
        timestamp=ts,
        status=status,
        summary=summary,
        issues=json.loads(issues_json),
        missing_artifacts=json.loads(missing_json),
    )


# ---------------------------------------------------------------------------
# Public API
# ---------------------------------------------------------------------------

def save_review(
    conversation_id: str,
    verdict: "Verdict",
    missing_artifacts: list[str],
    db_path: Path | None = None,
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
        timestamp = datetime.now(timezone.utc).isoformat()
        conn = _ensure_db(path)
        with conn:
            conn.execute(
                _INSERT_SQL,
                (
                    conversation_id,
                    timestamp,
                    verdict.status,
                    verdict.summary,
                    json.dumps(verdict.issues),
                    json.dumps(missing_artifacts),
                ),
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

        # If the database file doesn't exist yet, there's no history.
        if not path.exists():
            return []

        conn = sqlite3.connect(path)

        # Build query dynamically based on filter/limit.
        sql = "SELECT id, conversation_id, timestamp, status, summary, issues, missing_artifacts FROM reviews"
        params: list[object] = []

        if conversation_id is not None:
            sql += " WHERE conversation_id = ?"
            params.append(conversation_id)

        sql += " ORDER BY timestamp DESC"

        if limit is not None:
            sql += " LIMIT ?"
            params.append(limit)

        try:
            cursor = conn.execute(sql, params)
            rows = cursor.fetchall()
        finally:
            conn.close()

        return [_row_to_record(row) for row in rows]

    except sqlite3.OperationalError:
        # Table doesn't exist yet — treat as empty history, no warning needed.
        return []
    except Exception as exc:  # noqa: BLE001
        print(
            f"Warning: could not read review history: {exc}",
            file=sys.stderr,
        )
        return []
