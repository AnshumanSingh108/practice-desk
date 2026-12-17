# High-level design

Practice Desk lets accounting firms upload client documents (invoices, notices, agreements, scans), extracts them page by
page with evidence, and answers plain-language questions with citations that open the original page.

| Document | Contents |
|---|---|
| [01-architecture.md](01-architecture.md) | System diagram (upload → processing → indexing → chat) with firm and client boundaries, components, data and trust boundaries |
| [02-scale-and-capacity.md](02-scale-and-capacity.md) | Production assumptions, what scales separately, backlog and query signals, capacity plan, OCR fairness, dependency failure, shared-resource limits |
| [03-tradeoffs-and-cost.md](03-tradeoffs-and-cost.md) | Storage, indexing and cost trade-offs, rejected alternatives, known limitations and what I would do next |

Low-level design (API contracts, data model, access checks, job states, retry/dedupe rules, citation mapping, sequence
diagram) is in [../LLD](../LLD/README.md). Repeatable checks are in [../eval](../eval/README.md).

## Design principles

1. **Isolation is enforced on the server, in one place.** Every route that touches client data goes through one
   access module; retrieval filters by workspace in SQL, not in the UI.
2. **Ready means searchable.** A document turns *Ready* only in the same transaction that finishes indexing, so search
   never serves a half-built index, and older documents stay searchable while a new one processes.
3. **Evidence over fluency.** Answers are sentences copied from the documents with page and box; if the documents do not
   say, the answer is "Not found". Nothing is invented, and uncertain readings are flagged for a human.
4. **Failure is visible and bounded.** Jobs retry a fixed number of times with backoff, a bad file fails alone and says
   in which stage, and nothing loops forever.
5. **Small and explainable.** One Postgres database (data, queue, vectors, full-text), one API, one worker process type.
