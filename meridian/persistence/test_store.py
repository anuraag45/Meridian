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
    ReviewRecord,
    get_history,
    save_review,
)
from meridian.review.llm_reviewer import Verdict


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
        assert record.timestamp is not None
        assert isinstance(record.id, int)

    def test_get_history_with_no_filter_returns_all(self, db_path):
        """get_history without conversation_id returns all records."""
        v1 = Verdict(status="approved", summary="S1", issues=[])
        v2 = Verdict(status="rejected", summary="S2", issues=["issue1"])

        save_review("conv-1", v1, [], db_path=db_path)
        save_review("conv-2", v2, ["task.md"], db_path=db_path)

        records = get_history(db_path=db_path)
        assert len(records) == 2
        ids = {r.conversation_id for r in records}
        assert ids == {"conv-1", "conv-2"}

    def test_get_history_filtered_by_conversation_id(self, db_path):
        """get_history filters by conversation_id when specified."""
        v1 = Verdict(status="approved", summary="S1", issues=[])
        v2 = Verdict(status="rejected", summary="S2", issues=["issue1"])

        save_review("conv-match", v1, [], db_path=db_path)
        save_review("conv-other", v2, [], db_path=db_path)

        records = get_history(conversation_id="conv-match", db_path=db_path)
        assert len(records) == 1
        assert records[0].conversation_id == "conv-match"

    def test_get_history_with_limit(self, db_path):
        """get_history respects limit parameter."""
        v = Verdict(status="approved", summary="S", issues=[])
        save_review("c1", v, [], db_path=db_path)
        save_review("c2", v, [], db_path=db_path)
        save_review("c3", v, [], db_path=db_path)

        records = get_history(limit=2, db_path=db_path)
        assert len(records) == 2

    def test_ordering_is_most_recent_first(self, db_path):
        """Records are returned in descending order of timestamp."""
        # Using a small sleep or mocking timestamp is not needed since datetime.now(timezone.utc).isoformat()
        # naturally preserves real execution order as we execute sequentially.
        v = Verdict(status="approved", summary="S", issues=[])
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

    def test_save_review_swallows_db_error_and_prints_warning(self, capsys):
        """save_review should catch exceptions, print a warning to stderr, and never propagate."""
        verdict = Verdict(status="approved", summary="OK", issues=[])

        # Mock sqlite3.connect to raise a DB error.
        with patch("sqlite3.connect", side_effect=sqlite3.Error("Mocked Connection Error")):
            # Should not raise.
            save_review("conv-err", verdict, [], db_path=Path("/invalid/path"))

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
        verdict = Verdict(status="approved", summary="S", issues=[])
        save_review("conv-empty", verdict, [], db_path=db_path)

        records = get_history(db_path=db_path)
        assert len(records) == 1
        record = records[0]
        assert record.issues == []
        assert record.missing_artifacts == []
