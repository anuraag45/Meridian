# Meridian

Meridian compares a coding agent’s plan, checklist and walkthrough. A command mention can be a denial, an example or a fabricated transcript. The checker does not execute commands, inspect independent logs or attest to a build.

From the checkout root with Python 3.11+, run `python -m meridian.offline PATH_TO_FOLDER`. Put implementation_plan.md, task.md and walkthrough.md together in that folder. This standard-library mode reports missing artifacts, checklist counts and command mentions. It always exits 1 for human review. Semantic assessment and rubric verdicts require the separate configured model reviewer. Check CI before merging.

---

## What it does

For any given Antigravity conversation, Meridian reads three artifacts:

- **`implementation_plan.md`** — what was proposed before coding started
- **`task.md`** — a checklist tracking progress during the work
- **`walkthrough.md`** — what the agent claims was done, after the fact

It cross-references all three, deterministically checks whether verification commands named in the plan actually appear demonstrated (not just described) in the walkthrough, sends the assembled context to an LLM with an explicit review rubric, and returns a verdict with severity-scored issues. A set of deterministic guardrails — independent of LLM judgment — prevent the most dangerous failure modes: approving work with no plan to check against, or approving work the checklist itself says is incomplete.

## Installation

```bash
git clone https://github.com/anuraag45/Meridian.git
cd Meridian
python -m venv venv
venv\Scripts\activate        # Windows
# source venv/bin/activate   # macOS/Linux
pip install -r requirements.txt
```

Requires Python 3.10+.

## Configuration

Meridian needs a Gemini API key. Get one at [Google AI Studio](https://aistudio.google.com/apikey) — no billing required for the free tier.

**Windows (cmd):**
```cmd
set GEMINI_API_KEY=your-key-here
```

**Windows (PowerShell), or to make it permanent:**
```powershell
[System.Environment]::SetEnvironmentVariable("GEMINI_API_KEY", "your-key-here", "User")
```

**macOS/Linux:**
```bash
export GEMINI_API_KEY="your-key-here"
```

By default, Meridian looks for Antigravity conversations at `~/.gemini/antigravity/brain/`. Override with `--base-dir` on any command if yours lives elsewhere.

## Usage

Run with no arguments for an interactive menu — lists your conversations, lets you pick one, shows the review, and loops back for the next one until you quit:

```bash
python -m meridian.cli
```

Review a specific conversation, or the most recent one, without the interactive loop:

```bash
python -m meridian.cli review --conversation-id <id> --no-loop
python -m meridian.cli review --no-loop   # latest conversation
```

View past review history:

```bash
python -m meridian.cli history
python -m meridian.cli history --conversation-id <id> --limit 10
```

### Exit codes

| Code | Meaning |
|---|---|
| `0` | Approved |
| `1` | Changes requested, rejected, conversation not found, or nothing to review |
| `2` | Tool failure (missing API key, LLM call failed) |

## Git hook (optional)

Meridian can gate `git push` on the latest conversation's review verdict. See [`hooks/README.md`](hooks/README.md) for setup — install with `sh hooks/install.sh`, bypass with `git push --no-verify`.

## Architecture

```
meridian/
├── parser/        # Markdown → structured data (plan, task checklist, walkthrough)
├── discovery/      # Finds Antigravity conversation directories
├── review/         # Context assembly, evidence checking, LLM orchestration
├── persistence/    # SQLite history of past verdicts
└── cli.py          # Command-line interface
```

Full design rationale, standards, and the real bugs that shaped this architecture are documented in [`MERIDIAN_STANDARDS.md`](MERIDIAN_STANDARDS.md).

## Development

```bash
pip install pytest
python -m pytest meridian/ -v
```

A batch audit tool (`audit_batch_review.py`) can run every discoverable conversation through the live review pipeline for stress-testing — see its docstring before running it, since it makes real API calls.

## Status

All seven items of the original build roadmap are complete, followed by a comprehensive six-phase audit (`AUDIT_REPORT.md`) that found and fixed several real bugs, independently verified against actual data rather than trusted from test-pass counts alone. See `MERIDIAN_STANDARDS.md` for the full history and current known limitations.
