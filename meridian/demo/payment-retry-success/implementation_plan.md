# Payment Retry Policy

## Requirements
- REQ-1 Retry transient 503 responses with exponential backoff
- REQ-2 Persist idempotency keys to prevent duplicate charges

## Verification Plan
### Automated Tests
```sh
pytest tests/payments
ruff check payments/
```
