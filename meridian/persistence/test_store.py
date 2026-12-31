"""
meridian/persistence/test_store.py
-----------------------------------
Pytest unit tests for ``meridian.persistence.store``.

All tests run against a temp SQLite database path (never touching the real
~/.meridian/history.db).
"""

from __future__ import annotations

import sqlite3
import sys
from pathlib import Path
from unittest.mock import patch

import pytest

from meridian.persistence.store import (
    get_history,
    save_review,
)
from meridian.review.llm_reviewer import ScoredIssue, Verdict

# ---------------------------------------------------------------------------
# Test store/persistence logic
# ---------------------------------------------------------------------------


class TestPersistenceStore:
    """Tests for saving and retrieving review history."""

    @pytest.fixture
    def db_path(self, tmp_path) -> Path:
        """Return a path to a temporary database file."""
        return tmp_path / "test_history.db"

    def test_save_and_retrieve_round_trip(self, db_path):
        """Saving a review and querying history should return the record."""
        verdict = Verdict(
            status="approved",
            summary="Code looks great and tests pass cleanly.",
            issues=[],
            overall_severity="none",
        )
        missing_artifacts = ["walkthrough.md"]

        save_review(
            conversation_id="conv-abc",
            verdict=verdict,
            missing_artifacts=missing_artifacts,
            db_path=db_path,
        )

        records = get_history(db_path=db_path)
        assert len(records) == 1
        record = records[0]

        assert record.conversation_id == "conv-abc"
        assert record.status == "approved"
        assert record.summary == "Code looks great and tests pass cleanly."
        assert record.issues == []
        assert record.missing_artifacts == ["walkthrough.md"]
        assert record.overall_severity == "none"
        assert record.timestamp is not None
        assert isinstance(record.id, int)

    def test_get_history_with_no_filter_returns_all(self, db_path):
        """get_history without conversation_id returns all records."""
        v1 = Verdict(status="approved", summary="S1", issues=[], overall_severity="none")
        v2 = Verdict(
            status="rejected",
            summary="S2",
            issues=[ScoredIssue("issue1", "critical")],
            overall_severity="critical",
        )

        save_review("conv-1", v1, [], db_path=db_path)
        save_review("conv-2", v2, ["task.md"], db_path=db_path)

        records = get_history(db_path=db_path)
        assert len(records) == 2
        ids = {r.conversation_id for r in records}
        assert ids == {"conv-1", "conv-2"}

    def test_get_history_filtered_by_conversation_id(self, db_path):
        """get_history filters by conversation_id when specified."""
        v1 = Verdict(status="approved", summary="S1", issues=[], overall_severity="none")
        v2 = Verdict(
            status="rejected",
            summary="S2",
            issues=[ScoredIssue("issue1", "critical")],
            overall_severity="critical",
        )

        save_review("conv-match", v1, [], db_path=db_path)
        save_review("conv-other", v2, [], db_path=db_path)

        records = get_history(conversation_id="conv-match", db_path=db_path)
        assert len(records) == 1
        assert records[0].conversation_id == "conv-match"

    def test_get_history_with_limit(self, db_path):
        """get_history respects limit parameter."""
        v = Verdict(status="approved", summary="S", issues=[], overall_severity="none")
        save_review("c1", v, [], db_path=db_path)
        save_review("c2", v, [], db_path=db_path)
        save_review("c3", v, [], db_path=db_path)

        records = get_history(limit=2, db_path=db_path)
        assert len(records) == 2

    def test_ordering_is_most_recent_first(self, db_path):
        """Records are returned in descending order of timestamp."""
        # Using a small sleep or mocking timestamp is not needed since datetime.now(timezone.utc).isoformat()
        # naturally preserves real execution order as we execute sequentially.
        v = Verdict(status="approved", summary="S", issues=[], overall_severity="none")
        save_review("conv-oldest", v, [], db_path=db_path)
        save_review("conv-middle", v, [], db_path=db_path)
        save_review("conv-newest", v, [], db_path=db_path)

        records = get_history(db_path=db_path)
        assert len(records) == 3
        assert records[0].conversation_id == "conv-newest"
        assert records[1].conversation_id == "conv-middle"
        assert records[2].conversation_id == "conv-oldest"

    def test_get_history_on_nonexistent_db_returns_empty_list_not_error(self, tmp_path):
        """If the database file doesn't exist, get_history returns [] gracefully."""
        nonexistent = tmp_path / "does_not_exist.db"
        records = get_history(db_path=nonexistent)
        assert records == []

    def test_get_history_on_missing_table_returns_empty_list_not_error(self, db_path):
        """If DB file exists but table does not, get_history returns [] gracefully."""
        # Create an empty DB without the table.
        conn = sqlite3.connect(db_path)
        conn.execute("CREATE TABLE foo (x INTEGER)")
        conn.close()

        records = get_history(db_path=db_path)
        assert records == []

    def test_save_review_swallows_db_error_and_prints_warning(self, db_path, capsys):
        """save_review should catch exceptions, print a warning to stderr, and never propagate."""
        verdict = Verdict(status="approved", summary="OK", issues=[], overall_severity="none")

        # Mock sqlite3.connect to raise a DB error.
        with patch("sqlite3.connect", side_effect=sqlite3.Error("Mocked Connection Error")):
            # Should not raise.
            save_review("conv-err", verdict, [], db_path=db_path)

        captured = capsys.readouterr()
        assert "Warning: could not save review to history" in captured.err
        assert "Mocked Connection Error" in captured.err

    def test_get_history_swallows_db_error_and_returns_empty(self, db_path, capsys):
        """get_history should catch unexpected errors, print warning to stderr, and return []."""
        db_path.write_text("dummy")
        with patch("sqlite3.connect", side_effect=sqlite3.Error("Mocked Read Error")):
            # Should not raise, should return [].
            records = get_history(db_path=db_path)

        assert records == []
        captured = capsys.readouterr()
        assert "Warning: could not read review history" in captured.err
        assert "Mocked Read Error" in captured.err

    def test_empty_lists_round_trip_successfully(self, db_path):
        """Empty lists for issues and missing_artifacts are saved and loaded correctly."""
        verdict = Verdict(status="approved", summary="S", issues=[], overall_severity="none")
        save_review("conv-empty", verdict, [], db_path=db_path)

        records = get_history(db_path=db_path)
        assert len(records) == 1
        record = records[0]
        assert record.issues == []
        assert record.missing_artifacts == []
        assert record.overall_severity == "none"

    def test_mixed_severity_round_trip(self, db_path):
        """d) Full round-trip: mixed-severity ScoredIssues and overall_severity survive intact."""
        verdict = Verdict(
            status="changes_requested",
            summary="Review summary",
            issues=[
                ScoredIssue("Issue 1", "critical"),
                ScoredIssue("Issue 2", "minor"),
            ],
            overall_severity="critical",
        )
        save_review("conv-mixed", verdict, ["task.md"], db_path=db_path)

        records = get_history(db_path=db_path)
        assert len(records) == 1
        record = records[0]
        assert record.overall_severity == "critical"
        assert len(record.issues) == 2
        assert record.issues[0] == {"text": "Issue 1", "severity": "critical"}
        assert record.issues[1] == {"text": "Issue 2", "severity": "minor"}
        assert record.missing_artifacts == ["task.md"]

    def test_defensive_migration_check(self, db_path):
        """e) Create database with OLD schema, check ALTER TABLE columns & string-to-dict migration."""
        # Create OLD schema database
        conn = sqlite3.connect(db_path)
        conn.execute("""
            CREATE TABLE reviews (
                id                INTEGER PRIMARY KEY AUTOINCREMENT,
                conversation_id   TEXT NOT NULL,
                timestamp         TEXT NOT NULL,
                status            TEXT NOT NULL,
                summary           TEXT NOT NULL,
                issues            TEXT NOT NULL,
                missing_artifacts TEXT NOT NULL
            )
        """)
        # Insert a record with issues stored as list[str]
        conn.execute(
            """
            INSERT INTO reviews (conversation_id, timestamp, status, summary, issues, missing_artifacts)
            VALUES (?, ?, ?, ?, ?, ?)
        """,
            (
                "conv-old",
                "2026-07-06T10:00:00+00:00",
                "approved",
                "Old summary",
                '["old issue 1", "old issue 2"]',
                "[]",
            ),
        )
        conn.commit()
        conn.close()

        # Running save_review should trigger _ensure_db, run ALTER TABLE and data migration
        verdict = Verdict(status="approved", summary="S", issues=[], overall_severity="none")
        save_review("conv-new", verdict, [], db_path=db_path)

        # Retrieve history and verify migration results
        records = get_history(db_path=db_path)
        # Should contain both records
        assert len(records) == 2

        # Record "conv-new" (index 0 because ordered DESC by timestamp, or let's verify by conversation_id)
        conv_map = {r.conversation_id: r for r in records}

        # New record should have overall_severity == "none"
        assert conv_map["conv-new"].overall_severity == "none"
        assert conv_map["conv-new"].issues == []

        # Old record should have overall_severity == "moderate" (default)
        assert conv_map["conv-old"].overall_severity == "moderate"
        # Issues must be converted to list[dict]
        assert conv_map["conv-old"].issues == [
            {"text": "old issue 1", "severity": "moderate"},
            {"text": "old issue 2", "severity": "moderate"},
        ]

    def test_get_history_triggers_migration_on_old_schema_database(self, db_path):
        """Calling get_history() first on an old-schema database triggers migration and returns records."""
        # Create OLD schema database directly (missing overall_severity column)
        conn = sqlite3.connect(db_path)
        conn.execute("""
            CREATE TABLE reviews (
                id                INTEGER PRIMARY KEY AUTOINCREMENT,
                conversation_id   TEXT NOT NULL,
                timestamp         TEXT NOT NULL,
                status            TEXT NOT NULL,
                summary           TEXT NOT NULL,
                issues            TEXT NOT NULL,
                missing_artifacts TEXT NOT NULL
            )
        """)
        conn.execute(
            """
            INSERT INTO reviews (conversation_id, timestamp, status, summary, issues, missing_artifacts)
            VALUES (?, ?, ?, ?, ?, ?)
        """,
            (
                "conv-old-first",
                "2026-07-06T10:00:00+00:00",
                "approved",
                "Old summary",
                '["issue 1"]',
                "[]",
            ),
        )
        conn.commit()
        conn.close()

        # Call get_history FIRST (without calling save_review)
        records = get_history(db_path=db_path)

        assert len(records) == 1
        record = records[0]
        assert record.conversation_id == "conv-old-first"
        assert record.overall_severity == "moderate"
        assert record.issues == [{"text": "issue 1", "severity": "moderate"}]

    def test_get_history_skips_corrupt_row_and_warns(self, db_path, capsys):
        """get_history skips rows with malformed JSON and prints a warning for that row id."""
        # Create schema and insert one valid row and one corrupt row
        conn = sqlite3.connect(db_path)
        conn.execute("""
            CREATE TABLE reviews (
                id                INTEGER PRIMARY KEY AUTOINCREMENT,
                conversation_id   TEXT NOT NULL,
                timestamp         TEXT NOT NULL,
                status            TEXT NOT NULL,
                summary           TEXT NOT NULL,
                issues            TEXT NOT NULL,
                missing_artifacts TEXT NOT NULL,
                overall_severity  TEXT NOT NULL
            )
        """)
        # Row 1: Valid JSON
        conn.execute(
            """
            INSERT INTO reviews (conversation_id, timestamp, status, summary, issues, missing_artifacts, overall_severity)
            VALUES (?, ?, ?, ?, ?, ?, ?)
        """,
            (
                "conv-valid",
                "2026-07-27T10:00:00+00:00",
                "approved",
                "Valid summary",
                "[]",
                "[]",
                "none",
            ),
        )

        # Row 2: Corrupt JSON in issues column
        conn.execute(
            """
            INSERT INTO reviews (conversation_id, timestamp, status, summary, issues, missing_artifacts, overall_severity)
            VALUES (?, ?, ?, ?, ?, ?, ?)
        """,
            (
                "conv-corrupt",
                "2026-07-27T11:00:00+00:00",
                "rejected",
                "Corrupt summary",
                "{malformed_json",
                "[]",
                "critical",
            ),
        )
        conn.commit()
        conn.close()

        records = get_history(db_path=db_path)

        assert len(records) == 1
        assert records[0].conversation_id == "conv-valid"

        captured = capsys.readouterr()
        assert "Warning: skipping corrupted history record id=2" in captured.err


class TestStoreRegressions:
    def _verdict(self, **issue_kw):
        return Verdict(
            status="changes_requested",
            summary="s",
            issues=[ScoredIssue(text="t", severity="minor", **issue_kw)],
            overall_severity="minor",
        )

    def test_invalid_retention_env_does_not_discard_saved_review(self, tmp_path, monkeypatch):
        db = tmp_path / "h.db"
        monkeypatch.setenv("MERIDIAN_KEEP", "ten")
        save_review("c", self._verdict(), [], db_path=db)
        assert len(get_history(db_path=db)) == 1

    def test_history_readable_when_path_has_uri_special_characters(self, tmp_path):
        # '?' is illegal in Windows filenames; '#' and '%' are legal everywhere.
        name = "a#b%20d" if sys.platform == "win32" else "a#b?c%20d"
        db = tmp_path / name / "h.db"
        save_review("c", self._verdict(), [], db_path=db)
        assert len(get_history(db_path=db)) == 1

    def test_issue_reference_is_redacted_before_persistence(self, tmp_path):
        db = tmp_path / "h.db"
        secret = "AIza" + "x" * 30
        save_review("c", self._verdict(reference=f"file.py?key={secret}"), [], db_path=db)
        conn = sqlite3.connect(db)
        try:
            raw = conn.execute("SELECT issues FROM reviews").fetchone()[0]
        finally:
            conn.close()
        assert secret not in raw

    def test_compare_tolerates_non_string_reference_in_stored_issue(self, tmp_path):
        from meridian.persistence.store import compare

        db = tmp_path / "h.db"
        save_review("c", self._verdict(), [], db_path=db)
        conn = sqlite3.connect(db)
        conn.execute(
            'UPDATE reviews SET issues = \'[{"text": "t", "reference": 5}, {"text": "u", "reference": null}]\''
        )
        conn.commit()
        conn.close()
        save_review("c", self._verdict(), [], db_path=db)
        new, old = get_history(db_path=db)
        assert set(compare(new, old)) == {"new", "resolved", "recurring"}
