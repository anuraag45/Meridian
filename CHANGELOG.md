# Changelog

All notable changes to this project are documented here. The format follows
[Keep a Changelog](https://keepachangelog.com/en/1.1.0/) and the project uses
[Semantic Versioning](https://semver.org/).

## [Unreleased]

### Fixed

- The Evaluation Lab shows the server message and hides the Run button when `benchmarks/` is absent.
- `npm test` runs every `tests/js/*.test.js`; the release workflow re-checks the wheel contents.

### Added

- "Run live Gemini review" button in the hosted static demo, backed by the `docs/api/live-review.js` Vercel function (key only in `GEMINI_API_KEY`, fixed model and prompt, size and rate limits, quota fallback to the precomputed result). 31 new JS tests and a tracked-file secret scan; totals are now 537 Python and 44 JS tests.
- Dependabot updates for pinned GitHub Actions.

## [1.0.0]

First packaged release. The review engine, offline inspector and dashboard predate
this version; 1.0.0 adds the audit fixes, packaging, CI, Docker image, GitHub Action
and dashboard tests.

### Security

- The GitHub Action confines `path` and `junit` to `GITHUB_WORKSPACE` and neutralizes `@mentions`
  in comments built from artifact text.

### Fixed

- `npm test` uses an explicit file so it runs on Node 20 and 22 and on Windows shells.
- In-package `test_*.py` files and `conftest.py` are no longer shipped in the wheel (`setup.py` build hook).
- `/api/benchmarks` and `/api/benchmarks/run` answer with a clear JSON message instead of a 500
  when `benchmarks/` is absent (installed package).

### Added

- Release workflow fails when the pushed tag is not `v` plus `meridian.__version__`; the CI package job
  asserts the wheel ships `meridian/web` and `meridian/demo` and contains no test files.
- Third-party actions in workflows and `action.yml` are pinned to commit SHAs (version in a comment).
- `pyproject.toml` packaging with a `meridian` console command and `meridian --version`.
  The demo data now lives in `meridian/demo/` so `meridian serve --demo` works from an installed wheel.
- `ruff` and `mypy` configuration, with the existing findings fixed.
- CI jobs for lint, type checking, packaging (build, clean install, `meridian --help`) and
  the dashboard tests, next to the existing Python 3.10 and 3.11 test matrix.
- `Dockerfile` and `.dockerignore`. The image runs `meridian serve --demo` as a non-root user.
  `serve --host` stays loopback by default, and settings report `bind_localhost_only` truthfully
  for other bind addresses.
- Composite GitHub Action (`action.yml`) that inspects a pull request's agent artifacts,
  writes a job summary and posts one sticky comment. Offline and deterministic without a key.
  Comment logic is in `meridian/action.py` with tests (verdict mapping, truncation, redaction).
- Example consumer workflow `.github/workflows/meridian-review.yml`.
- 13 jsdom behavior tests for `meridian/web/app.js` (`npm ci && npm test`), replacing source-text regex tests.
- Animated demo GIF generated from the real demo by `scripts/make_demo_gif.py`.
- Release workflow that builds the sdist and wheel and attaches them to a GitHub release on `v*` tags.
  It does not publish to PyPI.

### Changed

- Source-text assertions in `meridian/test_web_contract.py` were replaced by behavioral JS tests.
- README, VALIDATION and standards documents report the current test counts (533 Python, 13 JS at 1.0.0).

### Fixed

The audit pass fixed server, store, provenance, CI import, LLM retry and dashboard bugs
(see `AUDIT_REPORT.md`), including:

- Server request handling and Host/Origin validation edge cases.
- SQLite history store errors no longer reported as "no history yet".
- JUnit provenance and GitHub CI import handling.
- LLM reviewer retry behavior.
- Dashboard rendering, keyboard handling, history reset and error states.

[Unreleased]: https://github.com/anuraag45/Meridian/compare/v1.0.0...HEAD
[1.0.0]: https://github.com/anuraag45/Meridian/releases/tag/v1.0.0
