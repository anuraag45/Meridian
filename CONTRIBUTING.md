# Contributing

Use a focused branch. Reproduce the defect with a synthetic fixture before changing behavior. Keep user conversations, history databases, keys and generated personal reports out of commits.

Run `python -m pytest -q` and `python evaluate.py` from the checkout root. Dashboard behavior tests run in jsdom: `npm ci && npm test` (Node 20 or later). They load `meridian/web/index.html` and `app.js` against the real demo output in `docs/demo-data.js`. Test offline with `python -S -m meridian.offline examples/reviews/export` and expect exit 1. The test fixture isolates SQLite and removes provider credentials. Mock new providers and cover invalid responses and blocked approvals. Never execute commands from artifacts.

For browser changes, install Playwright as a development tool, run `python -m playwright install chromium` and `python examples/check_dashboard.py` against the regenerated example. Set `BROWSER_CHANNEL=msedge` to use installed Edge. Inspect both screenshots. Include evidence for logic, accessibility, narrow layouts and compatibility in your change description.

Use dataclasses at component boundaries. Keep the standard-library scanner small and separate from the full Markdown token parsers. Add migration fixtures for older databases and exercise rollback and malformed rows. Explain dependency additions and disclose any untested platform or provider.

## Demo GIF

`examples/screenshots/demo.gif` is generated from the real demo server. Install the dev-only tools with `pip install -e '.[gif]'` and `python -m playwright install chromium`, then run `python scripts/make_demo_gif.py` from the repository root. If Playwright's bundled Node fails to start, set `PLAYWRIGHT_NODEJS_PATH` to a system `node`. Keep the file under about 1.5 MB. Playwright and Pillow are never runtime dependencies.

## Release checklist

1. Move the `[Unreleased]` entries in `CHANGELOG.md` under a new version heading and update the compare links.
2. Set the same version in `meridian/__init__.py` (the single source for `pyproject.toml`) and confirm `meridian --version`.
3. Run `ruff check .`, `mypy meridian`, `python -m pytest -q`, `python evaluate.py` and `npm test`. Update the README test badge to the `pytest --collect-only -q` count.
4. Merge to the default branch, then tag `vX.Y.Z` and push the tag. The release workflow builds the sdist and wheel and attaches them to a GitHub release. Nothing is published to PyPI.

