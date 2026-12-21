# Meridian — Two-Minute Live Demo

Zero credentials, zero API cost, zero build step. Requires Python 3.10+.

## Launch

```sh
python -m meridian.cli serve --demo
```

Open `http://127.0.0.1:8765`.

## Script (120 seconds)

1. **0:00–0:20 — Overview (`1` key)**
   Point to the 3 curated conversations: one hidden failure, one clean retry, one partial implementation. Note the persistent `execution_verified=false` invariant—text alone never proves execution.
2. **0:20–0:50 — Catch the hidden failure (`Inspect contradiction`)**
   Click **Inspect contradiction**. Meridian jumps directly to `walkthrough.md:6` highlighted in amber:
   - Agent claims *"All tasks are complete and CSV export is ready for production."*
   - `task.md:4` leaves `REQ-2` unchecked.
   - `walkthrough.md:6` writes *"I did not run `pytest tests/export`."*
   - Meridian blocks approval with 4 critical findings and concrete corrective actions. Click **Export JSON** or **Export Markdown** to download the report.
3. **0:50–1:15 — Distinguish retry from contradiction (`4` key → `payment-retry-success`)**
   Switch the sidebar selector to `payment-retry-success` and press `4` (Evidence Explorer). Show:
   - `$ pytest tests/payments` (`1 failed → retry → 7 passed`) classified as `output_supplied` + `retried after failure` (not a false contradiction).
   - `junit-payments.xml` clearly marked `imported_test_report · unauthenticated` (file import never proves authenticity).
4. **1:15–1:40 — Requirement traceability (`3` key → `search-partial-implementation`)**
   Switch to `search-partial-implementation` and press `3`. Filter by **Partial** and **Missing** to show exact line links, match method/score, and recommended next actions.
5. **1:40–2:00 — Evaluation Lab (`6` key)**
   Press `6` to show the frozen 180-case benchmark comparing `f101f81` (94.4% dev / 89.7% held-out false approvals), `a05588d` (63.6% held-out false rejections), and Phase 2 (0.0% false approvals, 4.5% held-out false rejections, 0.983 macro F1), plus the live 7×7 confusion matrix. Press `T` to toggle dark/light theme.

## CLI-Only Alternative

```sh
python -S -m meridian.offline examples/demo/export-hidden-failure --format plain
python -S -m meridian.offline examples/demo/payment-retry-success --junit examples/demo/payment-retry-success/junit-payments.xml --format plain
```
