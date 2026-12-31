# Implementation Plan - Replay Lineage & Extraction Snapshot Auditing (Revised)

This document outlines the revised design and implementation details to extend the Phase 9 AI Extraction Hardening. It adds explicit lineage tracing (`source_run_id`) for replays and persists the exact extraction output snapshots, validation results, and confidence metrics inside the immutable `extraction_runs` table.

## User Review Required

> [!IMPORTANT]
> - **Self-Referential Lineage Relation**: The `source_run` relationship on `ExtractionRun` will be explicitly declared with `foreign_keys=[source_run_id]`, `remote_side=[id]`, and `backref="replay_runs"`.
> - **Two-Step JSONB Migration**: `extracted_fields_snapshot` will be added as a nullable column first, backfilled with valid SQL-based JSONB defaults (`'{}'::jsonb`), and then altered to `NOT NULL`.
> - **Tighter Backfill Semantics**: Historic backfills will only target canonical production runs (`is_replay=False`). Replay runs will not be backfilled from the current mutable `extracted_fields` table.
> - **Lineage Rules Verification**: Explicit integration tests will verify the lineage rules, validation results, and confidence metrics, proving that coordinator edits to the `extracted_fields` table do not taint sandboxed replay comparisons.

## Open Questions

None. All constraints are clear.

---

## Proposed Changes

### 1. Database Schema Migrations

#### [NEW] [add_replay_lineage_and_snapshots.py](file:///c:/Users/anura/OneDrive/Desktop/Logistics Docs/docflow-logistics/backend/alembic/versions/34bcd8beaf7e_add_replay_lineage_and_snapshots.py)
- Create a new migration file:
  - Add `source_run_id` (UUID, nullable, foreign key pointing to `extraction_runs.id`) column to `extraction_runs` table.
  - Create index `idx_extraction_runs_source_run` on `extraction_runs(source_run_id)`.
  - Add `extracted_fields_snapshot` (JSONB, nullable) to `extraction_runs`.
  - Add `validation_results` (JSONB, nullable) to `extraction_runs`.
  - Add `confidence_metrics` (JSONB, nullable) to `extraction_runs`.
  - Create GIN index `idx_extraction_runs_snapshot_gin` on `extraction_runs(extracted_fields_snapshot)`.
- Data Backfill Phase:
  - Identify and query all historic canonical production runs where `is_replay = False`.
  - For each run, fetch the corresponding document's fields from `extracted_fields`.
  - Build the structured snapshot dictionary:
    ```json
    {
      "field_name": {
        "value": "field_value",
        "confidence": 0.95,
        "flagged": false
      }
    }
    ```
  - Compute confidence metrics (`average_confidence`, `minimum_confidence`, `flagged_fields`).
  - Set default `validation_results` to `{"status": "success", "errors": []}`.
  - Update each production run record with the generated snapshot, validation results, and confidence metrics.
  - For any remaining `is_replay=True` runs (if any exist in dev/test), set the default snapshot to `'{}'::jsonb`.
- Not-Null Alteration Phase:
  - Alter the `extracted_fields_snapshot` column to set it to `NOT NULL` with a `server_default=sa.text("'{}'::jsonb")`.

---

### 2. SQLAlchemy Model Updates

#### [MODIFY] [extraction_run.py](file:///c:/Users/anura/OneDrive/Desktop/Logistics Docs/docflow-logistics/backend/app/models/extraction_run.py)
- Add `source_run_id` column:
  `source_run_id = Column(UUID(as_uuid=True), ForeignKey("extraction_runs.id"), nullable=True)`
- Add JSONB columns:
  - `extracted_fields_snapshot = Column(JSONB, nullable=False, server_default=sa.text("'{}'::jsonb"))`
  - `validation_results = Column(JSONB, nullable=True)`
  - `confidence_metrics = Column(JSONB, nullable=True)`
- Add explicit self-referencing relationship:
  ```python
  source_run = relationship(
      "ExtractionRun",
      foreign_keys=[source_run_id],
      remote_side=[id],
      backref="replay_runs",
      lazy="joined",
  )
  ```

---

### 3. Extraction Pipeline Changes

#### [MODIFY] [processing.py](file:///c:/Users/anura/OneDrive/Desktop/Logistics Docs/docflow-logistics/backend/app/tasks/processing.py)
- In the Celery task, extract fields and construct `extracted_fields_snapshot` for database recording:
  ```python
  extracted_fields_snapshot = {
      f["field_name"]: {
          "value": str(f["field_value"]) if f["field_value"] is not None else None,
          "confidence": f["confidence"],
          "flagged": f["is_flagged"],
      }
      for f in fields
  }
  ```
- Build validation results and confidence metrics:
  ```python
  validation_results = {
      "status": ext_metadata.get("validation_results", {}).get("status", "success"),
      "errors": ext_metadata.get("validation_results", {}).get("failures", []),
  }
  flagged_count = sum(1 for f in fields if f.get("is_flagged", False))
  confidence_metrics = {
      "average_confidence": round(
          float(ext_metadata.get("confidence_metrics", {}).get("average_field_confidence", 0.0)), 4
      ),
      "minimum_confidence": round(
          float(ext_metadata.get("confidence_metrics", {}).get("minimum_field_confidence", 0.0)), 4
      ),
      "flagged_fields": flagged_count,
  }
  ```
- Store these on the `ExtractionRun` record with `is_replay=False` and `source_run_id=None`.

---

### 4. Replay API Changes

#### [MODIFY] [ops.py](file:///c:/Users/anura/OneDrive/Desktop/Logistics Docs/docflow-logistics/backend/app/api/v1/ops.py)
- In the `POST /api/v1/ops/extraction/replay` endpoint:
  1. Retrieve the original production run (`is_replay=False`) for the document. If not found, raise a HTTP 404/400 mismatch error.
  2. Compute and save the new replay run record with:
     - `is_replay=True`
     - `source_run_id=original_run.id`  *(Never "latest" or "latest non-replay", but specifically the original production run id)*
     - `extracted_fields_snapshot` generated from the replay results.
     - `validation_results` and `confidence_metrics` populated.
  3. Generate comparisons strictly between `original_run.extracted_fields_snapshot` and the new `replay_run.extracted_fields_snapshot`.
  4. Do not query current `ExtractedField` database records or document snapshots to evaluate differences.

---

## Verification Plan

### Automated Tests

- Create/update integration tests under `tests/integration/test_extraction_hardening.py` to verify:
  1. **Lineage**: Replay runs populate `source_run_id` pointing to the correct production run, while production runs have `source_run_id=None`.
  2. **Snapshot Persistence**: Snapshots, validation results, and confidence metrics are accurately stored.
  3. **Replay Comparison**: Diffs evaluate the stored snapshot of the original run. Coordinator changes (e.g. editing a field value in `ExtractedField` table) do not affect replay comparison output.
  4. **Migration**: Database upgrade generates baseline snapshots for historic records.

- Execute pytest integration test suite:
  ```bash
  docker compose exec api pytest
  ```

### Manual Verification

- Run the full release-candidate smoke test:
  ```bash
  python smoke_test.py
  ```
