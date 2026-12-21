# Review integrity audit and validation

## Findings at f101f81

| Area | Reproduction or observation | Current behavior |
|---|---|---|
| Offline | With `-S`, Markdown imports failed and a present plan appeared missing. Broad catches hid the cause. | A bounded standard-library reader records failures and scans all three inputs. |
| Evidence | `I did not run pytest tests/search` satisfied the old substring flag. A prefix or an extra argument could count. | The denial blocks approval. An exact command followed by supplied test totals is labeled output supplied. |
| Plan and checklist | Commands directly below a verification heading could disappear. Deep task nesting reused a child list as its own parent. | General verification sections and a parent per depth preserve structure. |
| Scope | No deterministic link from plan item to task to walkthrough. | Line-based matrix, missing links, negative claims and unmatched tasks. |
| Review | The prompt called textual matches demonstrated. An approving model could overlook absent evidence. | Data envelope, schema validation, bounded retry, citations and merged rule blockers. |
| Storage | Timestamp ties could reverse order. Baseline CLI tests wrote into the default user history. | ID breaks ties. Test isolation uses a temporary database. Versioned records retain hashes and measurements. |
| Integration | Latest conversation and prose matching could allow a push without the right review. | Explicit commit, conversation and snapshot binding. Only the tool exit status gates a push. |
| Documentation | Conflicting minimum Python versions, outdated claims about standalone commands and old hook behavior. | Tested interpreter versions, current contracts and reproducible examples in README. |

The original standards and audit include historical decisions. The root plan and its duplicate inside the package describe another project. They are preserved as parser examples. The repository sample now yields four file changes and two planned commands. No artifact command was run. Historical batch results were not reused as ground truth.

## Measured Windows results

| Interpreter | Baseline | Final |
|---|---|---|
| CPython 3.10.22 | 349 passed, 1 failed in 4.77 s | 411 passed in 3.99 s |
| CPython 3.11.18 | 350 passed in 4.15 s | 411 passed in 3.84 s |

The original 3.10 failure was `test_ordering_is_most_recent_first`. Two baseline runs inserted 16 fixture rows into the default history. Their IDs, fixture names and timestamps matched the two runs. Only those inserts were removed transactionally. The original 3,459 rows remained. Subsequent tests used isolated history. No production history migration was needed for validation.

Test dependencies included Markdown-it-py 4.4.0, Pydantic 2.14.4 and google-genai 2.33.0 on 3.10 or 3.12.0 on 3.11. No live model calls were made. The suite covers invalid bytes, missing and oversized files, malformed Markdown, nested tasks, Unicode, contradictory claims, prompt boundaries, provider failures, citations, usage, CLI subprocesses, migrations, storage failures and hook status handling.

Headless Edge tested search, empty results, keyboard interaction, finding expansion and horizontal overflow at 1280 × 900 light and 390 × 900 dark. Plain output was tested at 40, 80 and 132 columns. The tests measure character counts, which can differ from rendered widths for wide Unicode glyphs. Git Bash simulated review exits 0, 1 and 2 and a stale commit. No repository push was performed. Linux and macOS are configured in CI and were not run locally.

## Matched fixture evaluation

`evaluate.py` uses the same 16 walkthrough variants on both checkouts. It holds the plan and completed task constant and injects a provider that always approves. Each variant is run three times. The positive class for the approval experiment is a linked, complete artifact set with documented non-conflicting output. This is a test of documentation policy only. No fixture establishes real execution or implementation correctness.

| Metric | Baseline | Final |
|---|---|---|
| False approvals among 13 expected blocks | 13/13 | 0/13 |
| False rejections among 3 expected approvals | 0/3 | 0/3 |
| Exact state matches | 4/16 | 16/16 |
| Identical verdict across three runs | 16/16 | 16/16 |
| Exact extracted requirement set | unavailable | 16/16, one distinct plan |
| Median elapsed time over 48 reviews | 1.365 ms | 1.839 ms |
| Provider tokens | unavailable | unavailable |

The baseline flag maps to mentioned or absent. Micro-averaged precision and recall equal exact accuracy in this single-label task. Per-state precision is true positives divided by predictions of that state. Recall divides by labeled examples of that state. Undefined denominators are null. See [baseline](examples/baseline.json) and [current](examples/current.json). Timings include context construction, provider stub, parsing and safeguards, excluding imports, fixture writes and persistence. The additional checks cost 0.474 ms in this run. Results vary with machine load. These development fixtures are small and not held out. They cannot estimate population accuracy or provider quality.

```sh
python -m pytest -q
git worktree add --detach ../meridian-baseline f101f81
python evaluate.py --root ../meridian-baseline
python evaluate.py
```

Run the evaluator from the improved checkout. Avoid running old CLI tests against your normal home directory. The baseline evaluator does not persist reviews.

## Metric definitions and limits

Checklist counts include parent and child boxes. Linked counts require a matching completed task and a non-denied walkthrough reference. They do not measure implementation quality. Severity counts include both rule and model issues. Comparisons match normalized finding text and location across two reviews of one ID. Wording or line changes can appear as a removal and addition. Trend counts reflect issue volume, not quality scores. Model latency covers attempts and validation. Token totals use provider-reported counts when available.

The static HTML dashboard is a local snapshot, with no live editing or model invocation. History is limited to saved model reviews. Rule-based matching can miss paraphrases, complex Markdown, unusual command syntax and negation across paragraphs. Stable IDs improve matching. No independent execution verifier, code-diff analyzer or cryptographic attestation is included. Treat transcripts, model text and associations between artifacts and commits as claims. Inspect CI and code independently.
