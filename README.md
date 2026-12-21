# Meridian

Meridian reviews the consistency of a coding agent’s plan, checklist and walkthrough. It identifies missing work, conflicting claims and unsupported verification statements. Use it alongside code review and CI. Even an approved artifact review cannot attest that a command ran or that code works.

## Try it locally

Use Python 3.10 or newer. The full test suite ran on Windows with CPython 3.10 and 3.11. Start in the checkout root. The first command needs only Python’s standard library.

```sh
python -m meridian.offline examples/reviews/export --format plain
```

Exit 1 is intentional. The export example has an unfinished task, a partially linked requirement, a denied command and a conflicting completion claim. The [search example](examples/reviews/search) includes supplied output and still requires human review.

```text
REVIEW REQUIRED / export
4 blockers. 1 of 2 requirements linked.
[CRITICAL] Verification denied — pytest tests/export · rule / walkthrough.md:4
```

See the complete [terminal](examples/export.txt), [JSON](examples/export.json), [Markdown](examples/export.md) and [standalone HTML](examples/export.html) reports. Each was generated from the checked-in export fixture. Select formats with `--format plain|json|markdown|html`. Offline defaults to JSON.

## Install the full CLI

```sh
python -m venv .venv
# PowerShell
.\.venv\Scripts\Activate.ps1
# macOS or Linux
source .venv/bin/activate
```

Choose the activation command for your shell, then run these commands.

```sh
python -m pip install -r requirements.txt
python -m meridian.cli dashboard --base-dir examples/reviews --output local-review.html
python -m meridian.cli menu --base-dir examples/reviews
```

Open `local-review.html` locally. Each export creates a new snapshot and refuses to overwrite an existing file. Regenerate under a fresh filename to refresh it. It includes offline inspections and up to 30 saved model reviews per conversation ID. History includes prior summaries and findings, which can be sensitive. No server, remote assets or API key are required. Keep reports private.

![Desktop review with a finding expanded](examples/dashboard-1280.png)

[Mobile dashboard in dark mode](examples/dashboard-390.png) · [Interactive example snapshot](examples/dashboard.html)

Use Tab and Enter in the dashboard. Search by title or ID, select a conversation and expand a finding, artifact details or historical review. Task and claim columns show source line numbers. History compares adjacent reviews and lists finding counts from oldest to newest.

In the terminal, `/query` searches by name or ID, `d 1` previews offline findings, `1` requests a model review, and `q` exits. Run `python -m meridian.cli` without arguments for the default menu. Indicators show plan, checklist and walkthrough availability. Explicit report formats run once. Use `--format plain` for terminals without emoji support.

## Model review and history

The model receives parsed artifacts and inspection data. Review them for secrets first. Configure credentials through your shell or secret manager. Selecting a model review can incur provider charges. With Gemini set `GEMINI_API_KEY`. The following commands use your configured provider.

```sh
python -m meridian.cli review --base-dir examples/reviews --conversation-id search --no-loop
python -m meridian.cli review --base-dir examples/reviews --conversation-id export --format json
python -m meridian.cli history --conversation-id search --limit 10
python -m meridian.cli history --search export
python -m meridian.cli history --conversation-id search --compare
```

Comparison requires two saved reviews for one ID. Without an ID, `review` chooses the most recently modified conversation directory. Prefer explicit IDs in automation. The default conversation root is `~/.gemini/antigravity/brain`. Each direct child contains `implementation_plan.md`, `task.md` and `walkthrough.md`. Use UTF-8, optionally with a BOM. Linked files are never followed for review.

| Setting | Meaning |
|---|---|
| `--base-dir` | Conversation root for menu, review and dashboard |
| `MERIDIAN_LLM_PROVIDER` | `gemini` by default or `compatible` for a chat-completions endpoint |
| `MERIDIAN_MODEL` | Gemini defaults to `gemini-3.1-flash-lite`. Required for compatible endpoints |
| `MERIDIAN_ENDPOINT` | Complete HTTPS chat-completions URL, or HTTP on loopback for a local provider |
| `MERIDIAN_API_KEY` | Compatible endpoint bearer token, optional locally |
| `MERIDIAN_DB` | SQLite path, default `~/.meridian/history.db` |
| `MERIDIAN_KEEP` | Default 0 keeps all history. Positive integers permanently prune older rows for that ID after the next successful save |
| `--expect-digest` | Compare `metrics.digest` before and after model review. Requires an explicit conversation ID |

Review exits **0** for approval, **1** for changes, rejection or no reviewable conversation, and **2** for tool failures. Offline always returns **1** for a completed inspection. On provider failure the CLI can emit deterministic findings alongside exit 2. Always check the exit status. History and dashboard exit 0 on successful display or export. [Git hook installation and commit binding](hooks/README.md).

## How it works

```text
conversation directory
  └─ bounded UTF-8 reads + SHA-256 fingerprints
      ├─ shared inspection → trace matrix, command states, blockers
      │    └─ offline → human review → reports / local dashboard
      └─ Markdown-it parsers + inspection → context
           └─ provider → schema and reference checks → verdict safeguards
                ├─ report model → terminal / JSON / Markdown / HTML
                └─ SQLite → search, comparisons and trends
```

For reliable links, use `## Requirements` and bullets such as `- REQ-1 Export selected rows`. Repeat the ID in `- [x] REQ-1 Add export` and the walkthrough claim. Use `[ ]` for pending and `[/]` for in progress. Acceptance criteria, scope, file-change headings and unnumbered bullets also work. Without an ID, normalized literal wording must match. An unlinked task is a possible scope deviation. Missing links can block approval. A link records textual coverage only.

Put command lines in fenced blocks or inline code under `## Verification Plan`. Supported states are `absent`, `mentioned`, `recommended`, `denied`, `claimed`, `output_supplied` and `failed`. The classifier considers nearby language, arguments, continuations and output. It flags conflicting reports and some illustrative transcripts. Only non-suspicious supplied output clears the planned-command documentation check. `execution_verified` remains false. Meridian has no independently trusted execution source. The legacy Python `demonstrated` field records presence only.

Rule and model findings retain their source. Critical and moderate issues block approval. Minor observations can accompany approval. Model issues require an allowed artifact or line reference and a corrective action. Limits include 512 KiB per file, 500 requirements, 100 commands, additional work limits on large combinations, 200,000 model input characters, two attempts and 30-second transport timeouts. Split oversized reviews. The scanner supports common Markdown conventions, not every dialect or shell. A plausible fabricated transcript can look like output. Model citations establish a location, not truth.

SQLite migrations are additive. Legacy string findings are converted when read. Schema version 2 adds per-file hashes and provider metrics. Only summaries, issues, metadata and fingerprints are persisted. Common credential patterns are redacted on write, with no guarantee for arbitrary secrets. Do not reuse conversation IDs across projects sharing a database. A storage warning means history may be unavailable. It does not change the review result.

## Troubleshooting and development

- If nothing appears, point `--base-dir` at the parent of the conversation folders. Offline takes one conversation folder directly.
- If a provider fails, verify the endpoint, model access, structured JSON support and credentials. Run offline to isolate parsing issues.
- If reports disagree with intent, inspect line references, check fence closure and add stable IDs. Verify actual results against independent CI.
- For database errors, check permissions, available disk space and concurrent writers. Back up the database before changing retention.

```sh
python -m pip install pytest
python -m pytest -q
python evaluate.py
```

[Audit and evaluation](VALIDATION.md) · [Contribution guide](CONTRIBUTING.md) · [Project standards](MERIDIAN_STANDARDS.md). The original [audit](AUDIT_REPORT.md), batch results and design materials describe earlier versions. `audit_batch_review.py` can make many live requests. It is outside the test workflow.
