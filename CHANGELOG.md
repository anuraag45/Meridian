# Changelog

All notable changes to this project are documented here. The format follows
[Keep a Changelog](https://keepachangelog.com/en/1.1.0/) and the project uses
[Semantic Versioning](https://semver.org/).

## [Unreleased]

## [1.0.0]

First packaged release. The review engine, offline inspector and dashboard predate
this version; 1.0.0 adds the audit fixes, packaging, CI, Docker image, GitHub Action
and dashboard tests.

### Added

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
- README, VALIDATION and standards documents report the current test counts (529 Python, 13 JS).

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
