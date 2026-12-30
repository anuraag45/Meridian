# Contributing

Use a focused branch. Reproduce the defect with a synthetic fixture before changing behavior. Keep user conversations, history databases, keys and generated personal reports out of commits.

Run `python -m pytest -q` and `python evaluate.py` from the checkout root. Dashboard behavior tests run in jsdom: `npm ci && npm test` (Node 20 or later). They load `meridian/web/index.html` and `app.js` against the real demo output in `docs/demo-data.js`. Test offline with `python -S -m meridian.offline examples/reviews/export` and expect exit 1. The test fixture isolates SQLite and removes provider credentials. Mock new providers and cover invalid responses and blocked approvals. Never execute commands from artifacts.

For browser changes, install Playwright as a development tool, run `python -m playwright install chromium` and `python examples/check_dashboard.py` against the regenerated example. Set `BROWSER_CHANNEL=msedge` to use installed Edge. Inspect both screenshots. Include evidence for logic, accessibility, narrow layouts and compatibility in your change description.

Use dataclasses at component boundaries. Keep the standard-library scanner small and separate from the full Markdown token parsers. Add migration fixtures for older databases and exercise rollback and malformed rows. Explain dependency additions and disclose any untested platform or provider.
