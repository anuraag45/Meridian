# Meridian — Technical Interview Guide

A candid, engineering-first guide for walking senior engineers and AI/ML interviewers through Meridian's design, trade-offs, benchmark methodology, and limitations.

## Elevator Pitches

- **30-second pitch:** Coding agents write confident walkthroughs that don't always match what actually happened. Meridian cross-checks an agent's plan, task checklist, and walkthrough using deterministic rules first—catching hidden contradictions, skipped tests, missing requirements, and suspicious transcripts—with an optional LLM layer that can never override rule blockers.
- **90-second pitch:** I built Meridian after noticing coding agents claim *"all tests passed and every requirement is complete"* while leaving tasks unchecked or denying running tests. Instead of trusting an LLM alone (which is vulnerable to prompt injection and sycophancy), Meridian uses a dependency-free deterministic inspection engine shared across CLI, static snapshots, and a local loopback web app. When I replaced Phase 1's 16 synthetic fixtures with a frozen 180-case benchmark (`100 dev / 80 held-out`), I uncovered a 63.6% held-out false rejection rate and 18 real bugs. Fixing them dropped held-out false approvals to `0/58 (0.0%)`, false rejections to `1/22 (4.5%)`, raised evidence macro F1 from `0.531` to `0.983`, and cut p95 peak memory 7× (`522.5 → 75.6 KiB`). I also added an 80-case harder multi-framework challenge set (Maven/Gradle/Playwright/multilingual), safe JUnit XML import (XXE-blocked, explicitly unauthenticated), and a read-only GitHub Actions provenance adapter.
- **5-minute walkthrough:** Use [DEMO.md](DEMO.md) (`python -m meridian.cli serve --demo`) → show `export-hidden-failure` (0:00–1:30), `payment-retry-success` retry + unauthenticated JUnit XML (1:30–2:30), Traceability Matrix + ambiguity vs missing (2:30–3:30), Evaluation Lab `f101f81` vs `a05588d` vs Phase 2 + honest `ho-005` miss (3:30–4:30), and finish with limitations & next steps (4:30–5:00).

---

## 1. Why Meridian Exists

Coding agents produce persuasive narratives. In real workflows, an agent will write *"All tests pass and every requirement is complete"* when one checklist item is still unchecked, a planned test command was skipped, or a transcript contains inconsistent counts. Relying on an LLM alone to catch those failures fails under prompt injection and sycophancy. Meridian separates **deterministic consistency checking** from **model-assisted judgment** so blockers cannot be talked away.

## 2. Core Architecture Decisions

- **Single shared inspection engine (`meridian/review/inspection.py`)**: CLI offline mode, LLM review safeguards, static HTML exports, and the interactive local web server all call the exact same Python engine. No drift across interfaces.
- **Zero-dependency stdlib core**: `meridian.offline` and `meridian.server` run with standard library Python only (tested with `python -S`). Optional LLM dependencies (`google-genai`, `pydantic`, `markdown-it-py`) are only required for full parsing and model review.
- **Data-envelope prompting**: Artifacts sent to the LLM are serialized inside a single JSON payload without interpolating untrusted task text into system instructions.
- **Zero-build-step frontend**: Vanilla HTML/CSS/JS served over loopback HTTP with strict CSP and `textContent`-only rendering—zero supply-chain risk, instant startup, trivial maintenance.

## 3. Deterministic vs. LLM Evaluation

| Responsibility | Deterministic Rules | Optional LLM |
|---|---|---|
| File presence, encoding, size limits | Yes | No |
| Incomplete tasks, duplicate checkboxes, malformed boxes | Yes | No |
| Exact & lexical requirement linking + ambiguity flags | Yes | Assists with semantic nuance |
| Command classification, retries, denials, suspicious counts | Yes | No |
| Citation/schema enforcement & verdict ceiling | Yes | Cannot override blockers |
| Subtle prose contradictions & scope reasoning | Partial | Primary strength |

**Key invariant:** If deterministic safeguards find a blocker (missing artifact, open task, denied command, contradiction, ambiguous requirement), an approving LLM verdict is capped to `changes_requested` regardless of model output.

## 4. Evidence Provenance

Meridian distinguishes four provenance tiers:
1. `agent_statement` — text in `implementation_plan.md`, `task.md`, `walkthrough.md` (untrusted).
2. `user_transcript` — user-supplied terminal logs (hashed locally, authenticity unverified).
3. `imported_test_report` — JUnit XML reports parsed safely without DTD/ENTITY (hashed, `authenticated=False`, `execution_verified=False`).
4. `authenticated_ci` — reserved for cryptographically verified or API-fetched CI attestation (not yet integrated; honestly documented).

An imported file alone **never** sets `execution_verified=True` because anyone (or an agent) can write a passing XML file.

## 5. Evaluation Methodology

Phase 1 reported 16/16 on 16 small synthetic fixtures derived from the same author's assumptions. When tested against a frozen, independent 180-case benchmark (`100 dev` / `80 held-out`, 15 categories, zero cross-split near-duplicates), Phase 1's real numbers dropped sharply: **63.6% false rejection rate** and **0.531 evidence macro F1** on held-out.

Phase 2 methodology:
- Froze `cases_dev.json` and `cases_heldout.json` with SHA-256 hashes in `benchmarks/FROZEN_MANIFEST.json` **before** editing engine code.
- Iterated strictly on dev-split failures.
- Ran the held-out split cleanly **after** fixes completed and left its single failure (`ho-005`, 3-equals pytest banner) un-tuned.
- Reported Wilson 95% confidence intervals alongside point estimates, median/p95 latency, and `tracemalloc` peak memory.
- Separated deterministic stub evaluation from opt-in live LLM evaluation (`benchmarks/live_eval.py`).

## 6. False Approval vs. False Rejection Trade-Offs

In a merge/review gate, errors are asymmetric:
- **False approval** lets broken, unverified work ship silently (high cost).
- **False rejection** asks a human to glance at a transcript or clarify an ID (low cost, though too many cause alert fatigue—Phase 1's 63.6% FR rate made it unusable!).

Phase 2 drove **held-out false approvals to 0.0% (0/58)** while cutting **held-out false rejections from 63.6% (14/22) down to 4.5% (1/22)**.

## 7. Known Failure Cases & Limitations

- Non-standard runner banners (`===` instead of `====` in `ho-005`).
- Plausible fabricated transcripts with internally consistent numbers (e.g., forged `12 passed, 0 failed in 0.43s`) cannot be detected from text alone.
- Cross-paragraph semantic contradictions without explicit requirement IDs or keywords.
- Lexical paraphrase matching cannot bridge synonyms not in its small normalizer without embeddings.
- No git diff/AST verification yet.

## 8. Scalability

Streaming bounded reads (`64 KiB` chunks capped at `512 KiB/file`) cut p95 peak Python memory from **522.5 KiB to 75.6 KiB**. Hard complexity guards prevent quadratic blowups (`> 500` requirements, `> 100` commands, `O(N*M)` product caps). Median inspection takes **~11 ms** even including 40–75 requirement plans; p95 is **~35 ms**. For org-scale CI, Meridian would run statelessly as a webhook worker backed by Postgres instead of local SQLite.

## 9. Alternatives Considered

- **LLM-only reviewer**: rejected because prompt injections, sycophancy, and non-determinism break gating invariants.
- **React/Vite frontend**: rejected because a zero-build stdlib web app eliminates `node_modules` bloat, keeps `serve --demo` instant and offline, and cuts attack surface.
- **Full NLP/embedding model for requirement matching**: rejected for the deterministic core to keep offline mode dependency-free, fast, explainable, and reproducible.
- **Executing test commands automatically**: rejected outright as a severe arbitrary-code-execution vulnerability on untrusted agent artifacts.

---

## 10. Twenty Challenging Interview Questions & Answers

1. **Why not just ask GPT/Gemini to review the artifacts?**
   Models are vulnerable to prompt injection embedded in walkthroughs, suffer sycophancy toward confident prose, and have non-zero variance. Meridian puts deterministic rules in charge of hard invariants (presence, checkboxes, denials, contradictions, citations) and treats the model as an additive signal that cannot override blockers.

2. **How did you discover Phase 1's 100% score was misleading?**
   I built a frozen 180-case benchmark across 15 diverse categories and held out 80 unseen cases. Phase 1's 16/16 fixtures hid a 63.6% held-out false rejection rate caused by bugs like an English-word allowlist after commands and a trailing-period regex matching prose words as file paths.

3. **Walk through the worst bug you found in Phase 1.**
   `re.match(r"\s+(?:-|/|[.\w]+[/\\.]|&&|\|)", after)` treated *any* sentence-ending word like `"passed."`, `"locally."`, or `"successfully."` as a file path, silently dropping valid evidence lines as `absent`. Combined with a tiny allowlist of trailing words, it broke normal English walkthroughs.

4. **How do you distinguish a legitimate retry from a contradiction?**
   Chronologically. Each occurrence of a command is tracked as an attempt with its line number and state. A `failed` attempt followed chronologically by a passing `output_supplied` attempt marks `retried_after_failure=True` and `contradictory=False`. A `denied` + `claimed` pair, or a bare `passed` claim alongside `failed`, remains `contradictory=True`.

5. **How do you defend against prompt injection in reviewed artifacts?**
   First, deterministic rules ignore natural-language instructions. Second, when calling an LLM, all artifact strings stay inside one JSON data envelope separated from `_SYSTEM_PROMPT`. Third, Pydantic strict validation checks issue schema and requires citations from an allowlisted set of exact file/line references. Fourth, a verdict ceiling overrides `approved` whenever rule blockers exist.

6. **Why does an imported JUnit XML file still have `execution_verified=False`?**
   A file on disk carries no cryptographic proof of *who* generated it or *which commit* it ran against. Marking imported files `authenticated=True` would create a trivial bypass. Only an authenticated external CI API check (or signed attestation) should flip that bit.

7. **How do you prevent XXE and billion-laughs attacks when importing JUnit XML?**
   I cap raw payload size at 2 MiB and reject any XML containing `<!DOCTYPE` or `<!ENTITY` declarations via byte regex before invoking `xml.etree.ElementTree.fromstring`.

8. **Why keep `ho-005` failing on the held-out split instead of fixing it right away?**
   Fixing a single rule specifically for an inspected held-out failure leaks the test set into the model and destroys the integrity of the held-out estimate. Reporting 79/80 honestly and documenting the `===` banner limitation is scientifically stronger.

9. **What happened with peak memory dropping 7× (522 KiB → 75 KiB)?**
   Phase 1 called `stream.read(LIMIT + 1)` in a single call, which in CPython's `BufferedReader` pre-allocated ~512 KiB buffers even for tiny 200-byte Markdown files. Streaming in `64 KiB` chunks eliminated that waste while preserving the exact `512 KiB` hard cap.

10. **How does your requirement reconciliation engine distinguish ambiguous matches from missing requirements?**
    For un-ID'd requirements, it scores lexical overlap against every task and walkthrough line. If a single task matches two or more requirements closely (within 0.18 of the top score, both ≥ 0.45), it flags those requirements as `ambiguous` rather than silently linking both or calling them `missing`, and recommends adding explicit IDs.

11. **What are the weaknesses of lexical/morphological paraphrase matching?**
    It misses deep semantic paraphrases with disjoint vocabularies (e.g., *"throttle egress"* vs *"rate-limit outbound traffic"*) and can occasionally collide on generic domain words. That is why explicit IDs (`REQ-1`, `ENG-42`) remain the gold standard and ambiguous matches fail closed.

12. **How did Phase 1 baseline tests corrupt `~/.meridian/history.db`, and how did you prevent recurrence structurally?**
    In `f101f81`, `test_cli.py` invoked `main(["review"])` without overriding `db_path`, and neither `MERIDIAN_DB` nor a `conftest.py` existed, so each pytest run inserted 8 fixture rows into the user's real DB. I added a root-level `conftest.py`, switched `get_history()` to SQLite read-only URI mode, and added a runtime guard in `store.py` that raises if `PYTEST_CURRENT_TEST` is set while accessing `~/.meridian/history.db`.

13. **Why use `mode=ro` URI connections in `get_history()`?**
    Read queries should never acquire write locks or silently mutate legacy schemas. Opening SQLite with `?mode=ro` ensures inspecting history is safe on read-only snapshots, avoids lock contention, and preserves backward compatibility with v0/v1/v2 DBs dynamically via `PRAGMA table_info`.

14. **How do you prevent XSS in the web dashboard when rendering untrusted Markdown?**
    The frontend builds every DOM node via a helper (`el()`) that strictly uses `textContent` / `createTextNode`—never `innerHTML`—for all artifact content, findings, excerpts, and summaries, backed by a strict `Content-Security-Policy` header (`default-src 'self'; script-src 'self'`).

15. **How do you protect a local web server from DNS rebinding or CSRF?**
    It binds exclusively to `127.0.0.1` and validates the HTTP `Host` header against `{"127.0.0.1", "localhost", "::1"}`, rejecting any unexpected host with `403 Forbidden`. Requests that carry an `Origin` header must also name a loopback origin that matches `Host`, otherwise they get `403` (CSRF defense). Methods other than GET and POST return `405`, and unknown asset paths with a file extension return `404` JSON instead of the SPA page.

16. **How did you validate the `meridian.persistence.store.redact()` improvements?**
    Phase 1's regex missed JSON quoted keys (`"api_key": "value"`) because of the quote between key and colon, as well as AWS (`AKIA...`), Slack (`xoxb-...`), and JWT tokens. I added dedicated JSON/YAML quoted-key rules plus common token-prefix matchers and regression tests for every format.

17. **Why separate `PROMPT_VERSION` and `live_eval.py` from the deterministic benchmark?**
    Mixing stubbed deterministic metrics with real LLM outputs misleads readers about model accuracy and cost. `live_eval.py` requires an explicit `--confirm-live-calls` flag, records `model`, `prompt_version`, `prompt_tokens`, `completion_tokens`, and `latency_ms`, and writes to a separate file.

18. **How would you integrate Meridian with real CI in production?**
    Add a GitHub App / webhook receiver that fetches signed check-run results and artifact digests directly from the GitHub API for the exact pushed commit SHA, creating true `authenticated_ci` provenance records tied to immutable commit hashes and workflow run IDs.

19. **What happens if a provider returns malformed JSON or times out?**
    `review()` retries once (max 2 attempts, 30s transport timeout, 2s backoff before retrying a 429/503; 400/401/403/404 fail immediately), validates strict Pydantic JSON schema and citation membership, emits actionable recovery guidance (offline command, env var setup), exits `2`, and still prints the deterministic findings so reviewers aren't left blind.

20. **If you had two more weeks, what would you build next?**
    (1) Signed GitHub Actions attestation adapter for true `authenticated_ci` provenance. (2) AST/git-diff correlation to verify claimed modified files and exported symbols actually changed. (3) Opt-in live-model evaluation across Gemini, Claude, and local Qwen models on the frozen held-out split to measure model-added recall on subtle prose contradictions.
