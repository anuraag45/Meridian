# Meridian

![Meridian demo: overview, Inspect contradiction, highlighted walkthrough.md:6, evidence explorer, evaluation lab](examples/screenshots/demo.gif)

[![CI](https://github.com/anuraag45/Meridian/actions/workflows/test.yml/badge.svg)](https://github.com/anuraag45/Meridian/actions/workflows/test.yml)
![Tests: 537 Python + 44 JS](https://img.shields.io/badge/tests-537%20python%20%2B%2044%20js-brightgreen)
![Python 3.10 | 3.11](https://img.shields.io/badge/python-3.10%20%7C%203.11-blue)

**Meridian checks whether an AI coding agent's completion claims are supported by its own artifacts and evidence.**

Coding agents write confident walkthroughs. Sometimes they claim *"all tasks are complete"* while leaving checklist items unchecked, paraphrasing away planned requirements, or quietly skipping the test suite. Meridian cross-checks `implementation_plan.md`, `task.md`, and `walkthrough.md` to catch contradictions, missing requirements, unverified claims, and suspicious test transcripts—before a human approves or pushes the change.

> **Core invariant:** Text inside an artifact never proves execution. Meridian keeps `execution_verified: false` for all text statements and imported files until independently authenticated CI attestation exists.

---

## Try the 60-Second Demo (No API Key Required)

- **Live interactive demo:** https://meridian-demo-sigma-drab.vercel.app (hosted on Vercel; precomputed from real Meridian engine outputs on sanitized sample conversations).
- **Live local interactive demo (Python 3.10+, zero build step):**

```sh
python -m meridian.cli serve --demo
```

Follow the exact two-minute script in [DEMO.md](DEMO.md). Open `http://127.0.0.1:8765` and click **Inspect contradiction**:

1. **Hidden Failure Demo (`export-hidden-failure`)** — The agent claims *"All tasks are complete and CSV export is ready for production."* The plan requires `REQ-2` and `pytest tests/export`. The checklist leaves `REQ-2` open. The walkthrough writes *"I did not run `pytest tests/export`."* Meridian flags the contradiction, highlights `walkthrough.md:6`, and lists concrete corrective actions.
2. **Clean Review Demo (`payment-retry-success`)** — Completed requirements with a documented failed-then-retried test run (`1 failed → retry → 7 passed`) and an imported `junit-payments.xml` clearly marked **`unauthenticated`**.
3. **Partial Implementation Demo (`search-partial-implementation`)** — Mixed coverage (`1/3` linked, scope deviation task, skipped `ruff check search/`).

![Meridian Overview — light theme](examples/screenshots/overview-desktop-light.png)

| Review Workspace (Contradiction highlighted) | Evidence Explorer (Retry + JUnit Provenance) |
|---|---|
| ![Review Workspace](examples/screenshots/workspace-hidden-failure-light.png) | ![Evidence Explorer](examples/screenshots/evidence-retry-desktop-light.png) |

| Evaluation Lab (Dark theme, Confusion Matrix) | Mobile Workspace (390×844, zero overflow) |
|---|---|
| ![Evaluation Lab](examples/screenshots/eval-lab-desktop-dark.png) | ![Mobile Workspace](examples/screenshots/workspace-mobile-dark.png) |

Additional views: [Traceability Matrix](examples/screenshots/traceability-desktop-light.png) · [History & Diff](examples/screenshots/history-desktop-light.png) · [Settings & Diagnostics](examples/screenshots/settings-desktop-dark.png) · [Tablet Overview](examples/screenshots/overview-tablet-dark.png).

---

## Live Gemini on the hosted demo

The hosted static demo can run one real Gemini review on the sanitized demo artifacts. The button "Run live Gemini review" appears in the Review Workspace only in static-demo mode. It sends the plan, task and walkthrough text to the same-origin serverless function `docs/api/live-review.js` (source: `scripts/api/live-review.js`), which calls the Gemini REST API.

- **Output is labelled** `LIVE LLM OUTPUT (Gemini, not verified)` and always carries `execution_verified: false`. The precomputed deterministic result stays visible.
- **Key handling:** the key lives only in the Vercel environment variable `GEMINI_API_KEY` (Vercel dashboard > Project > Settings > Environment Variables, then redeploy). It is never committed, logged, or sent to the browser. This repository is public, so a CI test (`tests/test_no_secrets.py`) fails if a key-shaped string is tracked.
- **Deployment:** set the Vercel Project Root Directory to `docs/` so `docs/api/*` deploys as a function. Without the variable, or on GitHub Pages, the button is disabled with an explanation and the demo works as before.
- **Limits:** the model and prompt are fixed server-side, request bodies are capped at 16 KiB (6 KiB per artifact), and best-effort in-memory limits apply (5 per minute and 20 per hour per IP, 200 per day overall). Limits are per warm instance and reset on cold starts. On free-tier quota exhaustion or rate limiting the UI shows "Live review quota reached, showing precomputed result".

## Architecture

```text
conversation directory (plan, task, walkthrough) + optional JUnit XML
  └─ bounded UTF-8 reads (512 KiB/file) + SHA-256 fingerprints
       ├─ shared deterministic engine (stdlib only, no command execution)
       │    ├─ parser & CommonMark fence tracker
       │    ├─ multi-tier requirement reconciler (ID / exact / paraphrase / ambiguous)
       │    ├─ chronological evidence classifier (7 states + retry + anomaly checks)
       │    ├─ safe JUnit XML provenance importer (DTD/ENTITY rejected)
       │    └─ blockers & contradiction detector
       │         ├─ offline CLI (JSON / plain / Markdown / HTML)
       │         ├─ interactive local web app (127.0.0.1, zero build step)
       │         └─ static HTML snapshot exporter
       └─ optional LLM review (data envelope + Pydantic schema + citation gate)
            ├─ deterministic verdict ceiling (model cannot override blockers)
            └─ SQLite history (v3 additive schema, read-only queries, secret redaction)
```

---

## CLI Quick Reference

### Offline inspection (zero external dependencies)

```sh
python -m meridian.offline meridian/demo/export-hidden-failure --format plain
python -m meridian.offline meridian/demo/payment-retry-success --junit meridian/demo/payment-retry-success/junit-payments.xml --format json
```

Exit `1` is intentional for offline inspections because Meridian never approves changes without human or CI confirmation. Supported formats: `plain`, `json`, `markdown`, `html`.

### Full CLI (installs the `meridian` command with LLM review & Markdown-it parsers)

```sh
python -m venv .venv
# PowerShell: .\.venv\Scripts\Activate.ps1
# POSIX:      source .venv/bin/activate
python -m pip install .          # add [dev] for pytest, ruff and mypy

meridian --help
meridian serve --demo            # same as: python -m meridian.cli serve --demo
python -m meridian.cli serve --base-dir path/to/conversations --port 8765
python -m meridian.cli dashboard --base-dir meridian/demo --output local-review.html
python -m meridian.cli review --base-dir meridian/demo --conversation-id payment-retry-success --no-loop
python -m meridian.cli history --conversation-id export-hidden-failure --limit 10
python -m meridian.cli history --conversation-id export-hidden-failure --compare
```

### Docker

```sh
docker build -t meridian .
docker run --rm -p 127.0.0.1:8765:8765 meridian
```

Then open `http://127.0.0.1:8765`. The image runs `meridian serve --demo` as a non-root user. Inside a container the server must bind all interfaces so the published port is reachable, so the Dockerfile passes `--host 0.0.0.0`. Source and CLI users keep the default loopback bind. Always publish the port on `127.0.0.1` as shown, because the dashboard has no authentication. Requests still need a `localhost`, `127.0.0.1` or `[::1]` Host header, and the settings API reports `bind_localhost_only: false` when the bind address is not loopback. The Dockerfile has been linted but not yet built in CI.

### GitHub Action

Run Meridian on the agent artifacts in a pull request and get one sticky comment (updated on every push) plus a job summary:

```yaml
name: Meridian review
on: pull_request
permissions:
  contents: read
jobs:
  meridian:
    runs-on: ubuntu-latest
    permissions:
      contents: read
      pull-requests: write
    steps:
      - uses: actions/checkout@v4
      - uses: anuraag45/Meridian@main   # pin a tag or SHA in real use
        with:
          path: docs/agent-run            # folder with implementation_plan.md, task.md, walkthrough.md
          # gemini-api-key: ${{ secrets.GEMINI_API_KEY }}   # optional
          fail-on: none
```

| Input | Default | Meaning |
|---|---|---|
| `path` | auto-discover | Folder holding the three artifacts. Must be inside `GITHUB_WORKSPACE` (absolute paths, `..` and symlink escapes are rejected) |
| `junit` | none | Space-separated JUnit XML paths, relative to and inside `GITHUB_WORKSPACE`; names cannot contain spaces (offline mode; imported as unauthenticated evidence) |
| `gemini-api-key` | none | Optional secret. Empty runs the deterministic offline inspection with no network call |
| `comment` | `true` | Post or update the sticky PR comment |
| `fail-on` | `none` | `none`, `minor`, `moderate`, `critical` (highest issue severity) or `not-approved` |

Outputs: `verdict`, `exit-code`, `report-path`. The offline inspection exits `1` on purpose because it never approves a change, so the action does not fail on that exit code alone. It fails only when `fail-on` is met or the tool itself fails (exit `2`). Every report states `execution_verified: false`: text and imported files never prove a test ran.

Notes: pass the key only through the `gemini-api-key` input from a repository secret. Pull requests from forks get a read-only token, so the comment step skips with a notice and the report stays in the job summary. This repository uses the action in `.github/workflows/meridian-review.yml`.

Exit codes for `review`: **0** approved, **1** changes requested / rejected / missing conversation, **2** tool or provider failure (deterministic findings are still emitted).

---

## Evidence Classification

Meridian classifies every planned verification command into one of seven states without executing any command:

| State | Meaning | Example |
|---|---|---|
| `absent` | No valid matching reference in walkthrough | *(nothing, `xpytest`, `pytest tests/api/v2`, `# pytest tests/cache`)* |
| `mentioned` | Referenced descriptively or in an example/quote | `See pytest tests/search in CI`, `### Sample output\n\n$ pytest ...` |
| `recommended` | Future/suggested action, not a run | `Run pytest tests/pages before merging.` |
| `denied` | Explicitly skipped or not executed | `I did not run pytest tests/export.` |
| `claimed` | Asserts execution without supplied output | `Ran pytest tests/users`, `pytest tests/dates did not fail.` |
| `failed` | Latest run shows non-zero exit or failure | `$ pytest tests/csv\n2 failed, 3 passed` |
| `output_supplied` | Transcript includes runner output (still unverified) | `$ pytest tests/payments\n7 passed, 0 failed in 0.38s` |

Additional safeguards:
- **Chronological retry handling:** `1 failed` followed by a documented fix and `7 passed` resolves to `output_supplied` with `retried_after_failure=true` rather than a false contradiction.
- **Suspicious transcript detection:** flags `0 passed`, `no tests ran`, mismatched `collected N items` vs summary totals, mismatched Jest `Tests: P passed, T total`, implausible timings (`10000 passed in 0.00s`), and explicit `simulated`/`fabricated`/`placeholder` markers.
- **Negation awareness:** strips positive negated-failure phrases (`did not fail`, `no regressions`) before denial checks, and handles negated completion claims (`Not all tasks are complete`).

---

## Retrospective benchmark audit

The original split had 6 cross-split pairs above the 0.78 token Jaccard cutoff when large plans were included. Its manifest excluded that family from the overlap scan. The new partition keeps all standard plans in development and all large workflow plans, including incomplete variants, together in the holdout. The revised scan found 0 overlapping pairs. Both sets have already been seen during development. This is a stress check on one family with no evidence-state labels in the new holdout. It cannot estimate accuracy on new agent output.

Same-engine comparison from [the rerun](benchmarks/family-20261226T185105177977Z.json) at `ca350b5`. The earlier family-20261226T185021447071Z.json still used the old checker and is superseded for overlaps. Run `python benchmarks/run_families.py` to create a new dated result.

| Split | Correct approvals and blocks | False approvals / expected blocks | Evidence macro F1 (labels) |
|---|---:|---:|---:|
| original_dev | 100/100 | 0/72 | 0.988 (80) |
| original_heldout | 80/80 | 0/58 | 1.0 (59) |
| family_dev | 174/174 | 0/128 | 0.993 (139) |
| family_heldout | 6/6 | 0/2 | unavailable (0) |

### Historical comparison on the original split

The manifest checks file identity. It does not establish when tuning stopped.

These results evaluate **deterministic safeguards** using a fixed always-approving stub model (clearly separated from live LLM evaluation via `benchmarks/live_eval.py`).

### Held-out Split (`n = 80`, historical Phase 2)

| Metric | `f101f81` (Original) | `a05588d` (Phase 1) | **Phase 2** |
|---|---:|---:|---:|
| Approval Accuracy [95% CI] | 35.0% [25–46%] | 77.5% [67–85%] | **98.8% [93–100%]** |
| False Approval Rate (`FP / 58`) | 89.7% (52/58) | 6.9% (4/58) | **0.0% (0/58)** |
| False Rejection Rate (`FN / 22`) | 0.0% (0/22) | 63.6% (14/22) | **4.5% (1/22)** |
| Approval F1 | 0.458 | 0.471 | **0.977** |
| Evidence Macro F1 (`n = 59`) | 0.103 | 0.531 | **0.983** |
| Requirement Exact Match (6 cases) | 0.0% | 33.3% | **100.0%** |
| Contradiction F1 | 0.000 | 0.600 | **1.000** |
| Suspicious Transcript F1 | 0.000 | 0.429 | **1.000** |
| Latency median / p95 | 27.8 / 46.3 ms | 8.9 / 18.6 ms | **10.153 / 25.913 ms** |
| Peak Python memory p95 | 20.3 KiB | 522.5 KiB | **75.6 KiB** |

> **Honest failure analysis:** The single Phase 2 held-out miss (`ho-005`) uses a 3-equals header (`=== test session starts ===`) rather than pytest's usual `====` banner, causing the collector to stop early and classify it conservatively as `claimed` (safe false rejection, zero false approvals).
>
> **Phase 3 challenge dataset (`n = 80`, non-templated, multi-framework, assistant-authored synthetic):** Pre-refinement Phase 2 scored **95.0% accuracy [87.8–98.0% CI]**, **0.0% false approvals (0/49)**, **12.9% false rejections (4/31)**, and **0.873 evidence macro F1** (`benchmarks/results_challenge_phase2.json`). After adding general Maven, Gradle, Playwright, and 3-equals banner support, post-refinement Phase 3 scored **97.5% accuracy**, **0.0% false approvals (0/49)**, **6.5% false rejections (2/31)**, and **0.956 evidence macro F1** (`benchmarks/results_challenge_phase3.json`).
>
> **Disclosure:** All benchmark datasets are assistant-authored synthetic fixtures, not independent human-labelled production evidence. Live LLM evaluation is opt-in and has not been executed (`benchmarks/live_eval.py`). Real-world sanitized evaluation is implemented in `benchmarks/real_world_eval.py` and marked `pending` awaiting human annotation.

### Reproduce

```sh
python benchmarks/run_benchmark.py --split all --label phase3
python -m pytest -q
```

Live LLM evaluation is strictly opt-in and never runs without explicit consent:

```sh
python benchmarks/live_eval.py --confirm-live-calls --limit 6
```

---

## Configuration & Security Invariants

| Variable | Purpose |
|---|---|
| `MERIDIAN_LLM_PROVIDER` | `gemini` (default) or `compatible` OpenAI-style endpoint |
| `MERIDIAN_MODEL` | Model name (Gemini default: `gemini-3.1-flash-lite`) |
| `MERIDIAN_ENDPOINT` | HTTPS or loopback HTTP chat-completions URL |
| `GEMINI_API_KEY` (Gemini) / `MERIDIAN_API_KEY` (`compatible`) | Provider credential (never logged or returned by `/api/settings`) |
| `MERIDIAN_DB` | Override SQLite path (default `~/.meridian/history.db`) |
| `MERIDIAN_KEEP` | Retention cap per conversation (`0` = keep all) |

Security guarantees:
- Web dashboard binds strictly to `127.0.0.1`, validates `Host` headers against DNS rebinding, rejects cross-site browser requests whose `Origin` is not the same loopback origin (`403`; requests with no `Origin` header, such as curl or local scripts, are still accepted), answers non-GET/POST methods with `405` and unknown asset files with `404`, and sets a strict CSP (`default-src 'self'`).
- Untrusted artifact content is rendered via `textContent` (never `innerHTML`).
- JUnit XML imports reject `<!DOCTYPE` and `<!ENTITY` declarations (no XXE or entity expansion) and cap payloads at 2 MiB.
- Common secret patterns (`api_key`, JSON/YAML quoted keys, `Bearer`, `AIza...`, `sk-...`, `sk-ant-...`, `AKIA...`, `ghp_...`, `xoxb-...`, JWTs) are redacted before SQLite persistence.
- Root-level `conftest.py` plus a runtime guard in `store.py` block tests from ever reading or writing `~/.meridian/history.db`.
- `get_history()` uses SQLite read-only URI mode and never mutates legacy schemas.

---

## Known Limitations & Future Directions

- Lexical/morphological requirement matching cannot resolve arbitrary semantic paraphrases without IDs or embeddings.
- Text transcripts and imported JUnit XML files remain unauthenticated; real CI attestation requires wiring signed GitHub Actions / Buildkite / GitLab API checks.
- Meridian does not analyze git diffs or ASTs to verify that code actually implements claimed requirements.
- Live LLM accuracy was not measured on this machine (no paid API calls executed without explicit authorization); see `benchmarks/live_eval.py`.

See [INTERVIEW_GUIDE.md](INTERVIEW_GUIDE.md) for architecture deep dives and 20 technical interview Q&As, and [VALIDATION.md](VALIDATION.md) for the complete Phase 1 audit and Phase 2 validation log.
