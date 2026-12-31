# Payment Retry Walkthrough

Implemented REQ-1 exponential backoff with jitter capped at 30 seconds.
Implemented REQ-2 persistent idempotency key store with unique constraint protection.

## Verification

Initial test run caught an edge case when the Retry-After header was empty:

```sh
$ pytest tests/payments
1 failed, 6 passed in 0.41s
```

Patched header parsing and re-ran both checks:

```sh
$ pytest tests/payments
7 passed, 0 failed in 0.38s
$ ruff check payments/
All checks passed!
```
