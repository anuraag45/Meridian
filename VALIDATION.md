# Phase 2 Audit & Validation Log

## 1. Independent Critical Audit of Phase 1 (`a05588d`)

Reproduced defects on `a05588d` before modifying engine code:

| # | Defect Reproduced at `a05588d` | Root Cause | Phase 2 Fix |
|---|---|---|---|
| 1 | Failed command followed by passing retry marked `failed` + `contradictory=True` | Static priority order discarded attempt chronology | Chronological attempt tracking; sets `retried_after_failure=True` |
| 2 | `pytest tests/dates did not fail` classified as `denied` | `DENIAL` regex matched `not` inside negated failure | Strip positive negated-failure phrases before denial check |
| 3 | Multi-line pytest transcript downgraded to `claimed` | Only inspected `rows[i+1]`; blank line after `collected` broke scan | Multi-line window collector (up to 15 lines) bridging internal blank lines |
| 4 | `3 passed (tested failure path)` classified as `failed` | Soft `failure` regex fired on parenthetical description | Strip parenthetical prose before failure test when pass count present |
| 5 | `### Sample output\n\n$ pytest ...` missed example flag | Blank line cleared `example` state set by heading | Separate `example_heading` (scoped to next heading) and `example_block` |
| 6 | `$ pytest tests/orders && echo ok` classified as `absent` | Boundary check skipped commands followed by `&&` | Allow shell chaining (`&&`, `||`, `;`, `|`) while blocking extra flags/paths |
| 7 | `REQ-76` / `dev-027`..`dev-045` normal prose dropped as `absent` | Hardcoded trailing-word allowlist + `[.\w]+[/\\.]` matched `passed.` | Denylist actual CLI flags/paths instead of allowlisting English words |
| 8 | `ruff check api/` → `All checks passed!` missed | Regex `\b` after `!` never matches end-of-string | Remove invalid trailing `\b` after `!` |
| 9 | `example.com/parser` triggered simulated/example flag | Bare `example` matched package domain name | Negative lookahead excludes `example.com/.org/.net/.io/.dev/.local` and paths |
| 10 | Paraphrased requirements missed completely | Exact normalized string match only | Multi-tier reconciler (ID / exact / morphological paraphrase / ambiguity) |
| 11 | `Not all tasks are complete` triggered false contradiction | Unnegated regex search on walkthrough text | Guard global completion regex with preceding negation detector |
| 12 | `handles skipped records` / `fixed missing header` flagged as denial | Bare words `skipped`/`missing`/`pending` matched object nouns | Targeted denial verb phrases instead of bare nouns |
| 13 | `REQ-78A` / `ENG-42` IDs ignored | `IDENT` excluded trailing letters and general ticket prefixes | Extended ID matching with standard technical-prefix exclusions |
| 14 | Duplicate checklist entries unflagged; `1. [?]` missed | No duplicate detection; bullet regex excluded numbered lists | Added duplicate checklist blocker and numbered malformed checkbox regex |
| 15 | Inline prose `` `expected result` `` extracted as command | Space-only command heuristic | `_looks_like_command()` checks known runners, flags, and path prefixes |
| 16 | JSON secret `"api_key": "..."` and AWS/Slack/JWT leaked | Quote between key and colon broke regex | Dedicated quoted JSON/YAML secret rule + prefix matchers |
| 17 | `get_history()` ran `BEGIN IMMEDIATE` write transaction on reads | Called `_ensure_db()` even for queries | Read-only SQLite URI connection with dynamic legacy schema projection |
| 18 | Baseline pytest wrote 16 rows into `~/.meridian/history.db` | No root `conftest.py` or runtime test guard | Root `conftest.py` + `store._guard_test_isolation()` |

## 2. Frozen 180-Case Benchmark (`benchmarks/FROZEN_MANIFEST.json`)

- **Dev split:** 100 cases (`sha256: cccd4e0bf2d950c76af924d91c0aaca446fd5a8bdc2e27b302882c30915e52ff`)
- **Held-out split:** 80 cases (`sha256: 9cca2f1549ff4f00a32fdadfc9b8cbd8259604d603f140f361c97a06b28728ed`)
- **Cross-split near-duplicates (Jaccard ≥ 0.78):** `0`
- **Mode:** Deterministic safeguards with fixed always-approving stub model (separate from `benchmarks/live_eval.py`).

| Version | Split | Accuracy [95% CI] | False Approval | False Rejection | Approval F1 | Ev. Macro F1 | Req Exact | Contra F1 | Susp F1 | Med / P95 ms | P95 KiB |
|---|---|---:|---:|---:|---:|---:|---:|---:|---:|---:|---:|
| `f101f81` | dev | 32.0% | 94.4% (68/72) | 0.0% (0/28) | 0.452 | 0.119 | 0.0% | 0.000 | 0.000 | 25.0 / 31.6 | 21.4 |
| `f101f81` | held-out | 35.0% | 89.7% (52/58) | 0.0% (0/22) | 0.458 | 0.103 | 0.0% | 0.000 | 0.000 | 27.8 / 46.3 | 20.3 |
| `a05588d` | dev | 77.0% | 5.6% (4/72) | 67.9% (19/28) | 0.439 | 0.646 | 25.0% | 0.615 | 0.632 | 7.9 / 16.2 | 522.2 |
| `a05588d` | held-out | 77.5% | 6.9% (4/58) | 63.6% (14/22) | 0.471 | 0.531 | 33.3% | 0.600 | 0.429 | 8.9 / 18.6 | 522.5 |
| **Phase 2** | dev | **100.0%** | **0.0% (0/72)** | **0.0% (0/28)** | **1.000** | **0.988** | **100.0%** | **1.000** | **1.000** | 11.1 / 23.4 | **75.6** |
| **Phase 2** | held-out | **98.8%** | **0.0% (0/58)** | **4.5% (1/22)** | **0.977** | **0.983** | **100.0%** | **1.000** | **1.000** | 11.7 / 35.3 | **75.6** |

> Single held-out miss (`ho-005`): 3-equals `=== test session starts ===` header was not matched by the 4-equals banner pattern, safely defaulting to `claimed` (false rejection, zero false approvals). Left un-tuned intentionally.
> Single dev evidence-label diff (`dev-070`): classified as `mentioned` + `suspicious=True` because `(simulated output)` marks an illustrative transcript; still properly blocked approval.

## 3. Verification & Safety Checks

- **Tests:** At Phase 2 validation the suite ran on CPython 3.10.22 and CPython 3.11.18 (435 tests: 411 Phase 1 + 24 Phase 2). The current suite has 533 Python tests (`python -m pytest -q`) plus 13 jsdom dashboard tests (`npm test`); CI runs it on Python 3.10 and 3.11 across Linux, Windows and macOS.
- **Playwright (Edge headless):** Tested all 7 views, theme toggle, hero jump-to-line highlight, filter chips, conversation selector, keyboard shortcut `1`, zero console/page errors, zero horizontal overflow at `1280×900`, `768×1024`, and `390×844`.
- **Real database integrity:** Verified `~/.meridian/history.db` SHA-256 unchanged (`5762663117b5982b4bcbab5041847843d5a9b9384410e97d5f436e0bdc91ea76`, 3,459 rows, 303,104 bytes).
- **Live LLM calls:** None performed (requires explicit `--confirm-live-calls`).
