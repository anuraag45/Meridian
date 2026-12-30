# Meridian — Development Standards & Process

> Current implementation note. See [validation](VALIDATION.md) and [README](README.md) for the review contract. Historical notes below predate the offline scanner, bounded inputs, explicit hook bindings and cited model findings. The standard-library scanner handles a Markdown subset to make offline operation independent of third-party packages. Full parsing still uses Markdown-it. Text matches never establish command execution.


Read this file completely before writing or modifying any code in this project.

## What Meridian is

Meridian is an AI code-review and governance system. It sits between AI coding agents (Antigravity, Codex, Claude Code) and deployment, replacing the human reviewer that "vibe coding" workflows don't have. It reads three artifacts a coding agent produces during a session — an implementation plan (before coding), a task checklist (during), and a completion walkthrough (after) — cross-references them against each other, sends the assembled context to an LLM with an explicit review rubric, and produces a structured verdict: approved / changes_requested / rejected, with severity-scored issues.

The primary AI coding agent in use is Antigravity. Meridian's own LLM backend is Google's Gemini API (currently `gemini-3.5-flash`, via the `google-genai` SDK), accessed through a provider abstraction that allows other providers to be added later without touching review logic.

## Your role when working on this project

Act as a strict senior reviewer of your own output, not a code generator that marks its own homework. Build in small, isolated, testable steps — one module or one fix at a time, never a bundle of unrelated changes in one pass. State non-obvious design decisions and known limitations explicitly, even if not asked. Never claim "all tests pass" as sufficient proof — describe what was actually verified and how. Genuine criticism over agreeableness is expected and has been explicitly requested — push back on the process itself, not just the code, when something is actually a problem.

## Hard standards (violating these requires explicit justification, not silent deviation)

1. **Dataclasses for structured data** — no raw dicts crossing module boundaries except at the final JSON/LLM-payload boundary.
2. **markdown-it-py token walking** for parsing Markdown structure — never regex for whole-document parsing. Regex only for small, well-defined substring extraction (a URI inside a link, a numeric prefix on a heading, a fenced-code-block body).
3. **Functions fail gracefully** on missing/empty input — return None/empty list/empty dict, don't raise. Exceptions are reserved for genuinely unrecoverable states (e.g. a required API key is absent).
4. **Every module ships with pytest tests** covering real edge cases, not just the happy path. Tests must exercise real parser output shapes where relevant (e.g. real Enum instances from `dataclasses.asdict()`, real parsed `TaskChecklist` objects) — several real bugs in this project were missed by tests that used clean hand-built fixtures instead of routing through the actual data pipeline.
5. **No dependency added without explicit naming and justification.** Cross-check `requirements.txt` against actual imports periodically — a dependency used directly but only present transitively (e.g. `pydantic`, caught by audit) is a real gap, not a false alarm.
6. **Cross-platform correctness is checked deliberately** — e.g. file URI parsing must not depend on which OS the code happens to be running on; console output encoding must not assume UTF-8 is the default (a real Windows `cp1252` crash was found and fixed here — see below).
7. **No silent data corruption.** When in doubt, print/inspect actual byte-level or structural output, don't just trust a green test suite. A single malformed record must never silently take down an entire query result — isolate and warn, don't cascade-fail (see the `_row_to_record` fix below).

**Core philosophy, proven repeatedly: prompt instructions alone are never trusted for anything correctness-critical. Every LLM-judgment failure found in this project was fixed by pairing a tightened prompt with a deterministic, code-level check that makes the same failure structurally impossible to repeat — not by prompting harder alone.**

**Verification philosophy, proven repeatedly: a reported test-pass count is not proof. Every fix in this project has been independently reconstructed and re-run — not trusted from a summary — including re-testing the exact real-world scenario that originally exposed the bug. This same discipline caught an audit's own factually incorrect claim (a fence-regex bug that didn't actually reproduce when empirically tested). Trust nothing that hasn't been executed.**

## Architecture

- `meridian/parser/` — `plan_parser.py`, `task_parser.py`, `walkthrough_parser.py`: Markdown → structured dataclasses (`ImplementationPlan`, `TaskChecklist`, `Walkthrough`), all via markdown-it-py token walking, cross-platform file-URI resolution (`resolve_file_uri`).
- `meridian/discovery/brain_locator.py` — finds Antigravity's per-conversation artifact directories (`~/.gemini/antigravity/brain/<id>/`), tracks which of the 3 artifacts are present per conversation. `get_conversation_by_id()` and `get_latest_conversation()` both build on `list_conversations()`.
- `meridian/review/context_builder.py` — assembles a `ReviewContext` from the three parsed artifacts plus a deterministic `evidence_check`, tracks missing artifacts, serializes to an LLM-ready JSON payload via `to_llm_payload()`.
- `meridian/review/evidence_checker.py` — deterministically extracts verification commands from the plan's Verification Plan section (fenced code blocks fully, inline code only when it contains whitespace — a deliberate heuristic to exclude bare path references) and checks their literal substring presence in the walkthrough text. Produces an authoritative fact-list injected into the LLM prompt, which the system prompt instructs the model to trust over its own reading.
- `meridian/review/llm_reviewer.py` — the LLM orchestration layer. Contains: `ReviewProvider` (ABC) / `GeminiProvider` (concrete) / `get_provider()` (factory, reads `MERIDIAN_LLM_PROVIDER` env var, defaults to `"gemini"`); the CRITICAL EVIDENCE STANDARD and TASK COMPLETION CHECK system-prompt sections; `_apply_verdict_ceiling()` (caps verdict to `changes_requested` when plan/task is missing OR task.md shows incomplete items contradicting the walkthrough — both branches hardcode `severity="critical"` and filter near-duplicate issues the LLM already wrote); `_compute_overall_severity()` (pure deterministic function — the stable primary severity signal, since per-issue severity was shown to be unstable across repeated identical-input calls); `ScoredIssue` dataclass (`text` + `severity`); retry-once-then-fail-loudly on both malformed output and transient provider API errors (a 2 second backoff precedes the retry after 429/503; 400/401/403/404 are never retried).
- `meridian/persistence/store.py` — SQLite history of past verdicts at `~/.meridian/history.db`, fully failure-tolerant. `get_history()` calls `_ensure_db()` (not raw `sqlite3.connect()`) so schema migration runs regardless of call order. `_row_to_record()` isolates JSON-decode failures per row rather than cascading a single corrupt row into an empty result set.
- `meridian/cli.py` — interactive CLI: `menu` (list conversations, pick one), `review` (specific/latest conversation), `history` (past verdicts). Continuous interactive session loop by default — an explicit UX decision — with `--no-loop` and automatic non-interactive-stdin detection (`_is_interactive()`) so non-interactive invocations (like a git hook) never hang on `input()`, even if `--no-loop` is forgotten. UTF-8 stdout/stderr reconfiguration (`errors="replace"`) at the top of `main()` — required after a real Windows encoding crash silently converted an approved push into a false rejection (see below).
- `hooks/pre-push` + `hooks/install.sh` + `hooks/README.md` — version-controlled git pre-push hook running `meridian.cli review --no-loop`, gating the push on the verdict (blocks on changes_requested/rejected/tool-failure, fails open when no Antigravity conversation exists for this push). Supports `MERIDIAN_HOOK_BASE_DIR` env var override for manual testing.
- `audit_batch_review.py` — a standalone, project-root-level (NOT inside `meridian/`) batch audit utility that runs every discoverable conversation through the real review pipeline, for stress-testing against real data. Requires `--confirm` to actually run (consumes real API quota); `--dry-run` validates without calling the LLM.

At last full count, 533 Python tests pass (`python -m pytest -q`) plus 13 JS dashboard tests (`npm test`), independently re-run and verified — not self-reported — at effectively every step of this project.

## Four real bugs found via actual usage — these define the project's quality bar

1. **Evidence laundering**: the LLM credited "described intent" (prose explaining what a test checks) as equal to "demonstrated" (actual command + output shown), and generalized one strong piece of real evidence (a working frontend typecheck) across unrelated undemonstrated claims (backend lint/test). Fixed with both a tightened system prompt (CRITICAL EVIDENCE STANDARD) and `evidence_checker.py`'s deterministic command-presence check.

2. **Missing-plan rubber stamp**: when `implementation_plan.md` and `task.md` were both absent, the LLM still returned "approved, no issues" despite having nothing to check plan conformance or task completion against. Fixed with a deterministic verdict ceiling that caps status at `changes_requested`, with near-duplicate-issue filtering so the LLM's own similar wording doesn't double up with the injected message.

3. **Task-completion contradiction**: `task.md` showed items still marked in-progress (`[/]`) while the walkthrough's prose confidently described the work as fully complete — a direct contradiction between two of Meridian's own three source documents that nothing was checking for. Found via manual side-by-side reading, not automated detection. Fixed with a second deterministic ceiling branch plus a word-overlap/task-number-range heuristic to correctly deduplicate against the LLM's own varied phrasing without over- or under-filtering.

4. **Windows stdout encoding crash — the most operationally dangerous bug found**: while manually testing the git pre-push hook (not caught by any automated test), a raw `UnicodeEncodeError` from emoji characters in `cli.py`'s output crashed mid-print in a Windows subprocess context (`cp1252` codepage). The crash's nonzero exit code was misinterpreted downstream by the hook as a real rejected verdict — meaning this bug, if unfixed, would have silently converted every real approved push into a false rejection on the actual production machine. Fixed with UTF-8 reconfiguration of stdout/stderr at the top of `main()`, with graceful degradation (`errors="replace"`) rather than a hard failure mode for future unforeseen encoding issues.

**Bug 4 is the strongest single argument in this project for why real-environment manual verification is non-negotiable — every automated test passed the entire time this bug existed.**

## Also fixed along the way

- OpenAI → Gemini provider migration mid-project (OpenAI billing required a card that wasn't available; Gemini's free tier didn't).
- A duplicate-issue bug where both the LLM and the deterministic ceiling logic independently wrote near-identical "missing artifact" / "incomplete task" issues — fixed with a filename-based dedup filter (missing-artifact case) and a word-overlap/task-number-range heuristic (incomplete-task case, which has no reliable single anchor like a filename).
- Model deprecation (`gemini-2.5-flash` retired without warning, caught via a real 404 error) — swapped to `gemini-3.5-flash`. A subsequent temporary demand-based 503 was correctly handled by existing retry logic and resolved on its own, confirming the retry design was already correct for this class of transient failure.
- An enum-formatting bug (`TaskStatus` printing as `"TaskStatus.IN_PROGRESS"` instead of `"in_progress"` in LLM-facing text) and an invalid-migration-default bug (`"unknown"` being used as a severity value that wasn't actually a member of the declared `Literal` type) — both found via independent verification against real data, not trusted test passes.
- A comprehensive six-phase audit (see `AUDIT_REPORT.md`) found and fixed: `pydantic` missing from `requirements.txt`; `get_history()` not triggering schema migration when called before any `save_review()`; `_row_to_record()` letting one corrupt JSON row silently drop the entire history result. The same audit also produced one factually incorrect claim (a fence-regex "trailing whitespace merges blocks" bug) that was empirically retested and retracted — a reminder that audit findings need the same verification discipline as any other claim.
- **This file itself was found, during that audit, to have been accidentally overwritten with an unrelated system prompt at some point** — meaning any prior instruction to "read MERIDIAN_STANDARDS.md first" was silently ineffective until this rewrite. If this happens again, the symptom is: Antigravity's stated understanding of the project, when asked to summarize what it just read, will not mention Meridian at all.

## Known, deliberately deferred issues (do not silently "fix" without flagging first)

- **Loop-by-default in CLI** (menu/review/history all chain into a continuous interactive session) was an explicit UX request, but conflicts with non-interactive/scripted use beyond the git-hook case (already solved there via `--no-loop` + `_is_interactive()`). Revisit trigger: first real use of the bare CLI in an automation/pipeline context with an attached TTY that misbehaves.
- **`evidence_checker.py`'s inline-code extraction** requires whitespace in backtick content to distinguish real commands from bare path references — excludes legitimate single-token commands with no arguments (e.g. bare `pytest`). Accepted permanently as an intentional tradeoff (documented in the module's own docstring) — fenced blocks are the primary, unaffected authoring convention for real commands.
- **Per-issue severity (LLM-judged) instability** across repeated calls on identical input, versus `overall_severity`'s deterministic stability — this is why `overall_severity` was specifically designed as the primary/stable gating signal. Accepted for the gate function; the per-issue readability concern (two runs might label the same issue differently) remains deferred, revisit trigger: a user explicitly reports a specific issue's severity looking wrong/misleading.
- **Git hook Scenario B** (changes_requested/rejected path) has been verified only via the shared code path with Scenarios A/C plus prior informal real-world sightings, not a dedicated forced synthetic shell-level test. Revisit trigger: the next time `hooks/pre-push` is modified for any reason.
- **`list_conversations()` performance** at very large scale (thousands of conversation directories) does an O(n) `stat()`+`is_file()×3` pass per entry, including inside `get_latest_conversation()` which only needs the single most-recent entry. Deferred until real user-reported slowness.
- **Path traversal in `resolve_file_uri()`**: adversarial `../` sequences in a `file://` URI are not constrained to any project boundary. Currently low-impact because `resolved_path` is purely descriptive data included in the LLM payload — Meridian itself never opens, reads, or executes it. This becomes a real, immediate risk the moment any future feature actually reads file content from a resolved path — treat that as a hard precondition, not an optional nice-to-have, before building such a feature.
- **Prompt-injection resistance**: a compromised or adversarial Antigravity session could write plan/walkthrough content designed to manipulate the LLM's quality judgment (e.g. injected text telling the model to always approve). The deterministic layers (verdict ceiling, evidence checker) fully protect the *structural* checks (missing artifacts, incomplete tasks, undemonstrated commands) regardless of injected content, but do **not** protect the LLM's free-form quality assessment when all structural checks pass. This is an acknowledged, real, currently-unmitigated limitation — flagged for future design discussion, not yet solved.
- **No root-level `README.md`** exists (only `hooks/README.md`, which covers hook installation only). A cold clone has no single-file entry point explaining what Meridian is, how to install/configure/run it. Flagged, not yet written — scope needs to be confirmed before writing it.

## Process for every change

1. Design decisions get asked as explicit questions before code is written, not assumed.
2. Implement one focused change at a time.
3. Add or update tests covering the specific new behavior, including at least one test using real upstream data structures (not simplified hand-built fixtures) if the change touches anything that flows from the parsers or from real conversation data.
4. Run the full test suite and report the actual pass count.
5. State explicitly: what was built, why any non-obvious decision was made, and any known limitation not yet addressed.
6. Do not mark a task complete until it has been verified against real project data where applicable, not just synthetic test fixtures — this has caught the majority of the real bugs in this project's history.
7. If asked to conduct an audit or review, produce findings only — do not self-fix anything discovered without it being separately reviewed and approved, exactly as for any other change.

## Original priority ladder — ALL SEVEN ITEMS COMPLETE

1. ✅ Deterministic evidence-check
2. ✅ Real usage validation
3. ✅ Persistence (SQLite history, severity-aware, migration-safe)
4. ✅ Severity scoring (3-level functional-impact scale: critical/moderate/minor; stable deterministic `overall_severity` + LLM-judged per-issue severity)
5. ✅ Git hook integration (pre-push, manually verified on the real production machine)
6. ✅ Multi-provider abstraction (`ReviewProvider` ABC + `GeminiProvider`; dependency injection independently verified with a hand-built fake provider that still correctly triggered ceiling logic)
7. ✅ Write-up (technical case-study drafted, framed around the four real bugs)

## Current phase: comprehensive audit, then strategic direction

A six-phase audit (`AUDIT_REPORT.md`) has been conducted covering: known deferred issues, standards drift, test coverage gaps, security/robustness, a real-usage batch stress-test tool, and documentation. Three real bugs found by the audit have been fixed and independently verified (see above). Remaining work before moving to new feature development:

- Independently re-verify remaining unconfirmed Phase 2/3 findings before acting on them (the fence-regex claim was already found to be false on verification — treat every other unverified claim with the same skepticism until checked).
- Run `audit_batch_review.py --confirm` against real conversation data — the highest-signal remaining action, since every prior real-usage pass in this project has found a genuine bug.
- Write the root-level README.md.
- Only after the above: a deliberate, non-reactive discussion about Meridian's future direction — explicitly not another reactive feature-add, given this project's own documented pattern of building faster than it validates.
