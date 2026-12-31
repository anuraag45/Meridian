# Search Relevance Walkthrough

REQ-1 exact quoted phrase matching is implemented and covered by unit tests.
REQ-3 snippet highlighting is not yet implemented and remains pending.

## Verification

```sh
$ pytest tests/search
9 passed, 0 failed in 0.29s
```

I skipped `ruff check search/` until the remaining formatting updates are done.
