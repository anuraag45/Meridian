# Search Relevance Upgrade

## Requirements
- REQ-1 Support exact quoted phrase matching
- REQ-2 Normalize accented Unicode characters during indexing
- REQ-3 Highlight matched snippet ranges in API responses

## Verification Plan
### Automated Tests
```sh
pytest tests/search
ruff check search/
```
