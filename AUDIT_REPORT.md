> Historical audit. See [the current findings and measured results](VALIDATION.md) for the review-integrity branch.

# Meridian Comprehensive Audit Report

**Audit date:** 2026-07-27  
**Conducted by:** Antigravity audit agent  
**Scope:** Six-phase pre-feature-work audit of Meridian as it stands after completion of its original seven-item priority ladder.  
**Process rule:** Phases 1-4 and 6 produce findings only. Phase 5 produces one artifact. Each phase ends with an explicit stop-and-await statement.

---

## PRE-FLIGHT FINDING: MERIDIAN_STANDARDS.MD DOES NOT CONTAIN MERIDIAN CONTENT

> **CAUTION — this must be acknowledged before any phase findings are interpreted.**

The file at `Meridian_Standards.md` (3,826 lines, 187 KB) is the entire Claude.ai system prompt — verbatim. It contains zero Meridian-specific content. Full-text searches for "Meridian", "Hard standards", "deliberately deferred", "loop-by-default", "get_history", "overall_severity", and "Scenario B" all return no results.

This means:
1. The "Hard standards" section referenced in Phase 2 does not exist in that file.
2. The "Known, deliberately deferred issues" section referenced in Phase 1 does not exist in that file.
3. The priority queue section referenced in Phase 6 does not exist in that file.

**Impact on this audit:** The five deferred issues in Phase 1 are described in sufficient detail in the audit brief itself to be located and analyzed directly in actual code — I have done so. Phase 2 uses the seven standards as described in the audit brief. Phase 6 addresses this as a primary documentation gap.

**Required action:** Confirm whether `Meridian_Standards.md` was accidentally overwritten with the system prompt, or whether the actual standards document lives under a different filename. If it needs to be reconstructed, that should happen before Phase 6's findings are fully closed.

No code changes made. Proceeding to Phase 1.

---

## Phase 1: Deferred Issues Review

### Issue 1 — Loop-by-default in CLI conflicting with non-interactive/scripted use

**1. Current location:** `meridian/cli.py` lines 385-416. The `review` command, after completing, checks `if not parsed_args.no_loop and _is_interactive()` (line 412) and re-enters `_interactive_session()`. `_is_interactive()` (lines 52-54) checks `sys.stdin.isatty() and sys.stdout.isatty()`. The git hook correctly passes `--no-loop` (hooks/pre-push line 60).

**2. Real-world risk assessment:** No actual breakage observable. Realistic risk: an automation script running inside an IDE terminal (which has a TTY) would trigger the loop unexpectedly. Remains theoretical.

**3. Disposition: (b) Defer further.** Concrete revisit trigger: when Meridian is first used in a pipeline or automation context that has a TTY attached (e.g., GitHub Actions with `tty: true`, `script -e -c`, or a terminal multiplexer). At that point, add a `MERIDIAN_NO_LOOP=1` environment variable escape hatch. The `--no-loop` flag is already the correct documented mechanism.

---

### Issue 2 — `get_history()` swallowing `sqlite3.OperationalError` as "no history yet"

**1. Current location:** `meridian/persistence/store.py` lines 306-308. The `except sqlite3.OperationalError: return []` silently swallows the exception with the comment "Table doesn't exist yet — treat as empty history, no warning needed."

**2. Real-world risk assessment — REAL BUG EXISTS:** `get_history()` does NOT call `_ensure_db()` — it uses raw `sqlite3.connect()` (line 282). If a pre-migration database exists (missing the `overall_severity` column) and `get_history()` is called before any `save_review()` call in that session, the `SELECT ... overall_severity ...` query (line 285) raises `sqlite3.OperationalError: table reviews has no column named overall_severity`. This is silently swallowed, returning `[]` instead of real history. Real masking bug for users with old-schema databases who run `history` before `review`.

**3. Disposition: (a) Recommend fix now.** Fix: have `get_history()` call `_ensure_db()` instead of raw `sqlite3.connect()`. Alternatively, split the `OperationalError` catch to suppress only "no such table" errors and propagate other `OperationalError`s to the `except Exception` handler that prints a warning. Either fix is safe — the existing `test_get_history_on_missing_table_returns_empty_list_not_error` test continues to pass after either. **Requires explicit approval before implementation.**

---

### Issue 3 — `evidence_checker.py` inline-code extraction excluding single-token commands

**1. Current location:** `meridian/review/evidence_checker.py` lines 114-128, `_commands_from_inline()`. Condition `if content and " " in content` (line 124) excludes any inline-code span without a space. The module docstring (line 48) explicitly acknowledges this.

**2. Real-world risk assessment:** Purely theoretical. Real Antigravity verification plans almost universally include flags alongside commands. Fenced blocks capture single-token commands correctly and are the primary authoring convention.

**3. Disposition: (c) Accept permanently as an intentional design tradeoff.** Including every single-token inline-code span would cause far more false positives (file paths, module names, class names) than it would capture legitimate bare commands. Already documented in the module docstring.

---

### Issue 4 — Per-issue severity instability vs. overall_severity deterministic stability

**1. Current location:** Individual `ScoredIssue.severity` is LLM-set. `_compute_overall_severity()` (`llm_reviewer.py` lines 432-453) deterministically computes `overall_severity` from `verdict.status` and the set of individual issue severities.

**2. Real-world risk assessment:** The gate is unaffected — `overall_severity` and `verdict.status` are stable and drive the hook exit code and history record. The per-issue severity instability IS visible to humans reading detailed reports across two runs. No automated decision path uses per-issue severity directly.

**3. Disposition: (c) Accept as intentional for the gate function; (b) defer the per-issue readability concern.** Concrete revisit trigger: when a user explicitly reports that a specific issue's severity seems wrong and misleading, OR when per-issue severity enters any automated decision path.

---

### Issue 5 — Git hook Scenario B tested only via shared code path, not a forced synthetic test

**1. Current location:** `hooks/pre-push` lines 76-78. The `elif [ $exit_code -eq 1 ]` branch is described in the hook comments (lines 17-23) as a manual-verification-only scenario. No automated test runs `sh hooks/pre-push` against a mock brain directory with incomplete tasks to confirm the shell branch fires correctly.

**2. Real-world risk assessment:** The Python-layer verdict ceiling enforcement is well-tested. The shell script branch is simple and stable. Low risk.

**3. Disposition: (b) Defer further.** Concrete revisit trigger: when the hook is next modified for any reason. At that point, add a forced Scenario B shell integration test.

---

**Phase 1 complete. Awaiting review before proceeding to Phase 2.**

| Issue | Disposition |
|---|---|
| CLI loop-by-default | Defer — revisit on first TTY-attached pipeline usage |
| `get_history()` OperationalError masking | **Recommend fix now** — real silent masking bug |
| Single-token command exclusion | Accept permanently — documented tradeoff |
| Per-issue severity instability | Accept gate; defer per-issue readability concern |
| Scenario B not force-tested | Defer — add test on next hook modification |

---

## Phase 2: Standards Drift Check

Seven standards checked per module. Only CONCERN entries include justification.

**Standards used (from audit brief, since Meridian_Standards.md contains no Meridian content):**
- S1: Dataclasses for structured data, no raw dicts across module boundaries except at the JSON/LLM-payload boundary.
- S2: `markdown-it-py` token walking for Markdown parsing (parser modules only).
- S3: Functions fail gracefully on missing/empty input.
- S4: Tests cover real edge cases using real upstream data structures.
- S5: No dependency added without justification.
- S6: Cross-platform correctness handled deliberately.
- S7: No silent data corruption risk.

---

### `meridian/parser/plan_parser.py`

| Standard | Result |
|---|---|
| S1 Dataclasses | PASS |
| S2 markdown-it-py | PASS |
| S3 Graceful on empty | PASS |
| S4 Tests on real structures | PASS |
| S5 No unjustified deps | PASS |
| S6 Cross-platform | PASS |
| S7 No silent corruption | **CONCERN** |

**S7:** `_render_tokens_to_markdown()` prepends `"- "` to every `inline` token unconditionally, without a `list_depth > 0` guard. The `walkthrough_parser.py` copy has this guard; its docstring explicitly notes this divergence. If `_render_tokens_to_markdown()` were ever called on prose tokens in `plan_parser.py`, prose would be silently corrupted with fabricated bullet prefixes. Safe today only by call-site discipline.

---

### `meridian/parser/task_parser.py`

| Standard | Result |
|---|---|
| S1 | PASS |
| S2 | PASS |
| S3 | PASS |
| S4 | PASS |
| S5 | PASS |
| S6 | PASS |
| S7 | **CONCERN** |

**S7:** `_parse_checklist_items()` silently promotes orphaned deeply-nested items to root level (`root_items.append(item)` at the fallback path) without any warning. A malformed task list would produce a structurally incorrect `TaskChecklist` that misrepresents nesting depth, feeding incorrect data into `_incomplete_task_items()` and potentially affecting the verdict ceiling.

---

### `meridian/parser/walkthrough_parser.py`

All standards: PASS.

---

### `meridian/discovery/brain_locator.py`

All applicable standards: PASS. S2 not applicable (no Markdown parsing).

---

### `meridian/review/context_builder.py`

| Standard | Result |
|---|---|
| S1 | **CONCERN (minor)** |
| S2-S7 | PASS or N/A |

**S1 (minor):** `to_llm_payload()` serializes `plan`, `tasks`, and `walkthrough` via `dataclasses.asdict()` consistently, but serializes `evidence_check` via a manual comprehension. Functionally correct; inconsistent with the established pattern without documented justification.

---

### `meridian/review/evidence_checker.py`

| Standard | Result |
|---|---|
| S1-S7 | PASS or N/A |

RETRACTED — independently re-tested with the exact scenario described (a fenced block with a trailing-space closing fence immediately followed by another fenced block); the regex correctly separated both blocks with no merging. The original claim was based on reading the regex, not executing it, and was incorrect. No fix needed.

---

### `meridian/review/llm_reviewer.py`

| Standard | Result |
|---|---|
| S1-S4, S6-S7 | PASS or N/A |
| S5 | **CONCERN** |

**S5:** `pydantic` is imported directly (`from pydantic import BaseModel`) and used for `VerdictSchema` and `IssueSchema`, but `pydantic` is NOT listed in `requirements.txt`. Currently present as a transitive dependency of `google-genai`. If `google-genai` drops pydantic in a future release, this fails silently at install time.

**Provider-agnosticism re-verification (direct code inspection):**
- Retry loop: calls `provider.call_llm(user_message)` — provider-agnostic. PASS.
- `_apply_verdict_ceiling()`: operates on plain Python dicts and strings. PASS.
- `_compute_overall_severity()`: operates only on `verdict.status` and `verdict.issues`. PASS.
- Dedup heuristics: operate on strings only. PASS.
- `_build_user_message()`: pure string formatting. PASS.
- `get_provider()` hardcodes `"gemini"` — correctly in the factory function, NOT in any shared code path. PASS.

**Conclusion: the provider abstraction has NOT leaked Gemini-specific assumptions into shared code. Clean.**

---

### `meridian/persistence/store.py`

| Standard | Result |
|---|---|
| S1-S6 | PASS |
| S7 | **CONCERN** |

**S7:** `_row_to_record()` calls `json.loads(issues_json)` and `json.loads(missing_json)` without a try/except. If any row contains malformed JSON, `json.JSONDecodeError` propagates to `get_history()`'s broad `except Exception` handler, which returns `[]` — dropping ALL records, not just the corrupt row.

---

### `meridian/cli.py`

All standards: PASS.

---

### Phase 2 Summary of Concerns

| File | Standard | Concern |
|---|---|---|
| `plan_parser.py` | S7 | `_render_tokens_to_markdown()` lacks list_depth guard — safe only by call-site discipline |
| `task_parser.py` | S7 | Orphaned item silently promoted to root without warning |
| `context_builder.py` | S1 | `evidence_check` serialized manually, inconsistent with other fields |
| `evidence_checker.py` | S7 | RETRACTED — independently re-tested; claim was incorrect. No fix needed. |
| `llm_reviewer.py` | S5 | `pydantic` used but not in requirements.txt |
| `store.py` | S7 | `_row_to_record()` json.loads unguarded — one corrupt row drops all history |

**Phase 2 complete. Awaiting review before proceeding to Phase 3.**

---

## Phase 3: Test Coverage Gap Analysis

Ratings: **High** (wrong verdict or crash in realistic usage), **Medium** (plausible, low-consequence), **Low** (theoretical).

### Parser Edge Cases

**[High] Deeply nested task lists (depth 5+)**  
At depth 5+ with intermediate levels skipped, `_parse_checklist_items()`'s walk-up logic triggers the orphan-promote fallback, silently misplacing items. Misplaced items flow into `_incomplete_task_items()` and could produce incorrect verdict ceiling decisions.

**[High] Walkthrough with unnumbered or unusually-numbered `##` headings**  
When `_NUMBERED_RE` and `_LETTERED_RE` don't match (e.g., `## Changes Made`, `## A. Overview`), `number=""` and `letter=""` are silently set. Content is captured but any code relying on `section.number` being non-empty silently gets empty strings. No test covers this with body content verification.

**[Medium] Unicode/non-ASCII content in task or plan text**  
`_significant_words()` uses `re.findall(r"\b[a-z]{4,}\b")` which matches only ASCII letters. Non-ASCII word characters are silently excluded from duplicate-issue detection.

**[Medium] Malformed fenced code block closing fence (trailing whitespace)**  
RETRACTED — independently re-tested with the exact scenario described (a fenced block with a trailing-space closing fence immediately followed by another fenced block); the regex correctly separated both blocks with no merging. The original claim was based on reading the regex, not executing it, and was incorrect. No fix needed.

**[Low] Very large plan/walkthrough files (performance)**  
No test covers hundreds of sections or thousands of tokens.

---

### evidence_checker.py Gaps

**[High] False-positive substring match: plan command is a substring of a different walkthrough command**  
`cmd in wt_text` is plain substring. If the plan specifies `pytest tests/integration/` and the walkthrough contains `pytest tests/integration/full-suite/ --verbose`, the check marks the plan's command as DEMONSTRATED even though the actual command was broader/different.

**[High] Commands with nested backticks breaking `_INLINE_CODE_RE`**  
A command like `` `git log --oneline $(git rev-parse HEAD)` `` contains backticks inside backticks. `` _INLINE_CODE_RE = re.compile(r"`([^`]+)`") `` matches only to the first inner backtick, extracting a malformed fragment silently.

**[Medium] Plans with hundreds of verification commands (performance)**  
The `cmd in wt_text` O(n*m) check for each command is not performance-tested.

---

### llm_reviewer.py Gaps

**[High] LLM returns `summary=""` (empty string)**  
`_parse_verdict()` validates `summary` is a string but not that it is non-empty. An empty summary passes schema validation and produces a confusing report. No test covers this.

**[High] `_incomplete_task_items()` correctness at 50+ items**  
`_is_duplicate_incomplete_task_issue()` uses `_significant_words()` with a 4-character minimum, silently excluding domain terms "cli", "api", "sql". With 50+ incomplete items containing these terms, duplicate detection quality degrades. No test exercises >10 incomplete items.

**[Medium] Concurrent `get_provider()` calls under batch review**  
Each call instantiates a new `GeminiProvider` and `genai.Client`. Under concurrent batch usage, many simultaneous HTTP connections could be created. Untested.

---

### persistence/store.py Gaps

**[High] Concurrent writes — transaction timing under batch review**  
Two simultaneous `save_review()` calls that both trigger `_ensure_db()` migration could race on the ALTER TABLE. The migration exception handler catches and rolls back, but the rollback path's inner `except Exception` has a silent bare `pass`. Untested.

**[High] Corrupt JSON in `issues` column — all records dropped instead of just the bad row**  
Described in Phase 2. No test covers partial data corruption.

**[Medium] Very large history (thousands of records)**  
`fetchall()` with no LIMIT brings all rows into memory. No test exercises 1000+ records.

---

### cli.py Gaps

**[Medium] `_is_interactive()` in unusual terminal environments**  
Real cases where `isatty()` returns `True` incorrectly: `script -e -c "..."` on Linux, GitLab CI with `tty: true`, output piped through `less`. In these cases, `review` loops into the interactive menu unexpectedly.

**[Low] `_run_history()` return value discarded in `main()`**  
Line 380: `_run_history(...)` is called but its return value is not captured or returned. Currently harmless (always returns 0), but a silent inconsistency.

---

### Integration-Level Gaps

**[High] No true end-to-end pipeline test**  
All tests mock module boundaries. No single test exercises: real markdown files on disk → `list_conversations()` → `build_review_context()` → `evidence_checker.check_verification_evidence()` → `review()` with mocked provider → CLI output and exit code verification.

Proposed test structure:
```python
def test_full_pipeline_end_to_end(tmp_path):
    conv_dir = tmp_path / "brain" / "test-conv-id"
    conv_dir.mkdir(parents=True)
    (conv_dir / "implementation_plan.md").write_text(SAMPLE_PLAN_MD, encoding="utf-8")
    (conv_dir / "task.md").write_text(SAMPLE_TASK_MD, encoding="utf-8")
    (conv_dir / "walkthrough.md").write_text(SAMPLE_WALKTHROUGH_MD, encoding="utf-8")
    convs = list_conversations(base_dir=tmp_path / "brain")
    assert len(convs) == 1
    ctx = build_review_context(convs[0])
    payload = to_llm_payload(ctx)
    mock_provider = MockProvider(status="approved", summary="All good.", issues=[])
    verdict = review(payload, provider=mock_provider)
    assert verdict.status == "approved"
    assert verdict.overall_severity == "none"
```

**Phase 3 complete. Awaiting review before proceeding to Phase 4.**

---

## Phase 4: Security & Robustness Review

### 1. API Key Handling

Trace of `GEMINI_API_KEY`:
- **Read:** `get_provider()` in `llm_reviewer.py` reads `os.environ.get(env_var)`. Never read elsewhere.
- **Stored:** As `self.api_key` on `GeminiProvider` and passed to `genai.Client(api_key=api_key)`. Never serialized.
- **Printed:** Error message on missing key shows the placeholder `"AIzaSy..."` — NOT the actual key value.
- **Exception messages:** `ProviderAPIError` wraps API error message, code, and status — never the key.
- **Logged to history.db:** Only verdict and metadata — no key.

**Verdict: PASS.** API key is correctly isolated and never appears in any user-visible output, exception message, or persistence record.

---

### 2. SQLite Injection Surface

| Query | Parameterized? |
|---|---|
| `CREATE TABLE IF NOT EXISTS reviews (...)` | N/A — no user data |
| `PRAGMA table_info(reviews)` | N/A |
| `UPDATE reviews SET issues = ? WHERE id = ?` | YES |
| `INSERT INTO reviews (...) VALUES (?, ?, ?, ?, ?, ?, ?)` | YES — all 7 values bound |
| `SELECT ... WHERE conversation_id = ? ... LIMIT ?` | YES — both params bound |

**Verdict: PASS.** No raw string interpolation of user- or LLM-controlled data into SQL text anywhere.

---

### 3. File Path Handling — Path Traversal Analysis

`resolve_file_uri()` in `plan_parser.py` does NOT constrain the resulting path within the project directory. On adversarial input `file:///c:/../../../../Windows/System32/config`, the function produces a traversal path without any boundary check.

**The path traversal is real.** However, `resolved_path` is only included in the LLM JSON payload as descriptive data — **Meridian never opens, reads, writes, or executes `resolved_path`.**

**Verdict: CONCERN but LOW current impact.** Future risk: any feature that opens or reads `resolved_path` would be immediately exploitable. Pre-condition for any future "show file diff" feature: add `Path(resolved_path).resolve()` + project-root boundary check.

---

### 4. Adversarial Content / Prompt Injection

**What the deterministic layers DO protect:**
- `_apply_verdict_ceiling()` forces `changes_requested` when artifacts are missing or tasks are incomplete — regardless of LLM output. Injected text cannot bypass this.
- Evidence check is purely deterministic string matching.
- Schema validation enforces well-formed JSON with valid status values.

**What is NOT protected:**
- The LLM's `status`, `summary`, and `issues` content CAN be influenced by injected text in the plan/walkthrough body.
- The deterministic ceiling only escalates on structural grounds. It does NOT protect against adversarial manipulation of the LLM's quality assessment when all structural checks pass.

**Verdict: Real and significant concern for a governance tool.** The deterministic layers provide meaningful defense for structural completeness but cannot protect against manipulation of quality judgments.

**Recommendation (flag, do not implement):** Future design discussion: (a) stronger system prompt instruction to distrust override-directing content; (b) dual-run comparison as a consistency signal; (c) stricter separation of structured deterministic data from LLM-reviewed prose.

---

### 5. Persistence Failure Guarantees — Migration Unguarded Paths

All outer failures in `_ensure_db()` (mkdir, connect, CREATE TABLE, commit) propagate correctly to `save_review()`'s outer guard. The inner migration exception handler catches `PRAGMA` query failures, prints a warning, and returns `conn` with a potentially unmigrated schema.

**New unguarded failure path from migration logic:** If `PRAGMA table_info` raises, `conn` is returned unmigrated. The next `get_history()` call (which does NOT call `_ensure_db()`) then fails on `overall_severity` column, silently returns `[]`. This is the Phase 1 Issue 2 masking bug — the migration has widened the silent-failure window.

**Verdict:** No new crash path. But the migration has added a new scenario where history data is silently invisible rather than correctly migrated.

---

### 6. Denial-of-Service via Resource Exhaustion — `list_conversations()`

With 10,000 conversations: `list_conversations()` performs ~40,000 syscalls (1× stat per dir for sort key + 3× is_file per dir for artifact discovery). `get_latest_conversation()` calls `list_conversations()` in full just to take `[0]` — an O(n log n) sort is done just to get the maximum-mtime entry.

**Recommendation (flag, do not fix):** Implement a fast-path for `get_latest_conversation()` when user-reported slowness occurs.

**Phase 4 complete. Awaiting review before proceeding to Phase 5.**

---

## Phase 5: Batch Audit Tool

See `audit_batch_review.py` at the project root. This is a one-off audit utility — NOT inside `meridian/`, NOT part of the installed package.

### Usage

```bash
# Validate imports and print conversation list without API calls
python audit_batch_review.py --dry-run

# Full run — WARNING: consumes real API quota
export GEMINI_API_KEY="your_key_here"
python audit_batch_review.py --confirm

# Save results to custom output file
python audit_batch_review.py --confirm --output my_results.md

# Spot-check only the first N conversations
python audit_batch_review.py --confirm --limit 10
```

### What to Look For in Results

After running, examine `audit_batch_review_results.md` for:
- Rows where `exception` is non-empty — these indicate crashes requiring investigation.
- Conversations where the verdict seems wrong relative to remembered work.
- Aggregate exception count — ideally zero.

**Phase 5 complete — `audit_batch_review.py` created at the project root. Do NOT execute without setting `GEMINI_API_KEY` and passing `--confirm`.**

---

## Phase 6: Documentation & Onboarding Audit

### 1. Is the "Known, deliberately deferred issues" section still accurate?

The section does not exist in any file (see pre-flight finding). When the standards document is reconstructed, it should reflect Phase 1 dispositions:
- **Issue 2 (get_history masking):** Escalate from "deferred" to "recommend fix."
- **Issue 3 (single-token exclusion):** Reclassify from "deferred" to "accepted permanently."
- **Issues 1, 4, 5:** Remain deferred with updated concrete revisit triggers per Phase 1 findings.

### 2. Does the priority queue section still make sense?

No priority queue exists in any current file. Appropriate replacement structure for when it is written:
- A section describing the audit process (when to re-run, what each phase covers).
- A "deferred work" section capturing Phase 1-4 deferred items as the new priority queue.
- A "completed work" archive for the seven original items.

### 3. What is tribal knowledge that only lives in conversation history?

A new developer with only the codebase would not know:

**Architecture rationale (not documented anywhere in code):**
- Why `_compute_overall_severity()` exists: LLM per-issue severity was unstable, so a deterministic layer was added. Not explained in code.
- Why `_apply_verdict_ceiling()` exists: the LLM occasionally approved conversations with missing artifacts or incomplete tasks. The problem scenario is undocumented.
- Why evidence check uses exact substring matching (not fuzzy): the decision rationale — false positives from fuzzy matching were worse than false negatives — is not documented.
- Why `get_history()` does not call `_ensure_db()`: appears to be an oversight but a new developer cannot determine if this was intentional.

**Design decisions not in any file:**
- Why `gemini-3.1-flash-lite` specifically: the 503s comment gives a partial hint, but the full decision history is undocumented.
- Why `pre-push` and not `post-commit`, `pre-receive`, or a CI check: not documented.
- Why the dedup heuristic in `_is_duplicate_incomplete_task_issue()` exists: the problem (LLM double-counting incomplete tasks) is not explained in any comment.

### 4. Is there a README.md at the project root?

**No.** The project root contains `Meridian_Standards.md` (Claude system prompt), `implementation_plan.md` (a past session plan), `requirements.txt`, and source directories. No README.md explains:
- What Meridian is and what problem it solves.
- How to install (`pip install -r requirements.txt`), configure (`GEMINI_API_KEY`, brain directory), or run.
- How to install the git hook.
- What the exit codes mean (0=approved, 1=changes_requested/rejected, 2=tool failure).

The only user-facing documentation is `hooks/README.md` (2,619 bytes), covering hook installation only. Anyone cloning this repository without conversation history has no entry point.

**Flag as recommendation:** Write a root-level README.md. Scope needs confirmation before implementation — do not implement here.

**Phase 6 complete — all six phases complete.**

---

## Consolidated Recommendations

| Priority | Finding | Phase | Action Required |
|---|---|---|---|
| **CRITICAL** | `Meridian_Standards.md` contains no Meridian content | Pre-flight | Investigate overwrite; reconstruct actual standards document |
| **High** | `get_history()` silently returns `[]` on pre-migration databases | Phase 1/4 | Recommend fix: call `_ensure_db()` in `get_history()` — requires approval |
| **High** | `pydantic` imported but not in `requirements.txt` | Phase 2 | Add `pydantic` to requirements.txt before transitive dep removal causes import failure |
| **High** | No end-to-end integration test | Phase 3 | Write pipeline test when next adding any pipeline-level feature |
| **High** | `_row_to_record()` json.loads unguarded — one corrupt row drops all history | Phase 2/4 | Recommend fix: per-row try/except — requires approval |
| **Medium** | Path traversal in `resolve_file_uri()` — no impact today | Phase 4 | Flag as pre-condition for any future file-reading feature |
| **Medium** | Prompt injection / LLM adversarial content | Phase 4 | Flag for design discussion; mitigations described above |
| **Medium** | `list_conversations()` O(n) stat calls — slow for large brain dirs | Phase 4 | Defer until user-reported slowness |
| **Medium** | No root-level README.md | Phase 6 | Recommend writing; confirm scope before implementation |
| **Low** | `plan_parser._render_tokens_to_markdown()` lacks list_depth guard | Phase 2 | Document explicitly; safe today by call-site discipline |
| **Low** | `task_parser` orphaned item silent promotion | Phase 2 | Add warning log if fixed; low impact in practice |
| **Low** | `evidence_checker` fence regex merges on trailing-whitespace closing fence | Phase 2 | RETRACTED — claim was incorrect; regex works properly |
| **Low** | Scenario B hook test gap | Phase 1 | Defer to next hook modification |
