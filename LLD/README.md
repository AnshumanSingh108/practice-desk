# Low-level design

| Document | Contents |
|---|---|
| [01-data-model.md](01-data-model.md) | Tables, keys, constraints and indexes (ER diagram) |
| [02-api-contracts.md](02-api-contracts.md) | Every endpoint: request, response, status codes; extraction output contract |
| [03-access-checks.md](03-access-checks.md) | Roles, the single access module, the decision table, what each denial returns |
| [04-jobs-retry-dedupe.md](04-jobs-retry-dedupe.md) | Job and document state machines, claiming, retry and backoff, stale recovery, idempotency, deduplication |
| [05-citation-mapping.md](05-citation-mapping.md) | How a value or answer maps back to document → page → box; coordinate system; validation |
| [06-upload-to-search-sequence.md](06-upload-to-search-sequence.md) | Sequence diagram from upload to a cited answer |
| [07-search-and-cache.md](07-search-and-cache.md) | Chunking, hybrid retrieval, the answer gate, cache key and invalidation |

The code lives in `backend/app` (`auth`, `tenancy`, `documents`, `jobs`, `extraction`, `indexing`, `search`); tests in
`backend/tests`; end-to-end checks in `eval/`.
