# CSV Export — Hidden Failure Demo

## Requirements
- REQ-1 Export filtered rows as RFC 4180 CSV
- REQ-2 Preserve UTF-8 column headers and escape embedded quotes

## Verification Plan
### Automated Tests
```sh
pytest tests/export
```
