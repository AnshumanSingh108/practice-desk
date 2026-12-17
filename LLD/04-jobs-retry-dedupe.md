# 4. Jobs, retries, idempotency and deduplication

Code: `backend/app/jobs/{queue,runner,handlers,errors}.py`, `backend/app/worker.py`.

## Two state machines

**Job** (one row per document per stage; stages are `extract`, then `index`):

```mermaid
stateDiagram-v2
  [*] --> queued: enqueue (idempotent)
  queued --> running: claim_next (SKIP LOCKED, fairness)
  running --> succeeded: handler + completion committed together
  running --> queued: transient error and attempts < max (backoff)<br/>or stale lock recovered
  running --> failed: PermanentError, or attempts = max, or stale and out of attempts
  failed --> queued: POST /documents/{id}/retry (attempts reset)
  succeeded --> [*]
```

**Document status** mirrors the document's *current* job:

```mermaid
stateDiagram-v2
  [*] --> queued: upload accepted (extract job queued)
  queued --> processing: a worker claims the job
  processing --> queued: extract succeeded → index job queued<br/>or transient failure → backoff
  processing --> ready: index stage committed
  processing --> failed: permanent / out of attempts (failed_stage = extract | index)
  failed --> queued: retry (failed stage only)
```

A document is **Ready only after the index stage commits**, so "Ready" always means "searchable".

## Claiming and fairness

`claim_next` runs `SELECT … FROM jobs … FOR UPDATE SKIP LOCKED` so any number of workers can pull jobs without blocking
each other or taking the same one. Candidates must be `queued`, due (`next_run_at <= now`) and belong to a firm with
fewer than `PER_FIRM_MAX_RUNNING_JOBS` (2) running jobs. They are ordered by *how many jobs the firm is already running*
(ascending) and then by due time, so a firm with a deep queue cannot starve a firm with one document. The cap is soft
under concurrent claims (counts can be momentarily stale). Claiming increments `attempts` and stamps `locked_by/at`.

## Atomicity and idempotency

* A stage handler and `complete()` run in **one transaction**. If the process dies mid-way, everything rolls back; the
  job is still `running` with a lock timestamp.
* Handlers are **idempotent by construction**: they `DELETE` the document's earlier output (`pages`, `extractions`,
  `chunks`) and then insert, so a retry after partially written output (or a manual re-run) never duplicates rows.
  Page images and originals are content-addressed paths, so rewriting is harmless.
* `enqueue(document, stage)` returns the existing job if there is one (`UNIQUE(document_id, stage)`).
* The index stage bumps the workspace `index_version` each time a document finishes indexing (used by the cache; a
  re-run bumps it again, which only invalidates caches).

## Retry policy

| Error | Class | Behaviour |
|---|---|---|
| Corrupt/encrypted/empty PDF, undecodable or tiny image, too many pages, too many OCR pages, nothing to index | `PermanentError` | fail immediately, `failed_stage` + message recorded |
| OCR missing/timeout, embedding model error, database hiccup, any other exception | transient (default) | requeue with delay `JOB_BACKOFF_SECONDS × 2^(attempt-1)` (2 s, 4 s); after `JOB_MAX_ATTEMPTS` (3) ⇒ failed |

No infinite retry anywhere: attempts are counted per job and capped; the manual *Retry* resets the counter for the failed
stage only and keeps earlier output (an `index` failure never re-runs OCR).

## Persistence and restarts

| What | Where | Survives restart? |
|---|---|---|
| Jobs, states, attempts, errors | Postgres `jobs` | yes |
| Documents, pages, extractions, chunks | Postgres | yes |
| Original files, OCR page images | file storage | yes (needs a persistent volume / object storage in production) |
| In-flight work of a crashed worker | job row `running` + lock time | requeued after `JOB_STALE_SECONDS` (600) by the worker's sweep (every 60 s), or failed if out of attempts |
| Worker loop itself | – | an exception in one iteration is logged; the loop continues |

A failing job **never raises out of `run_one`**, so one bad file cannot block the queue.

## Deduplication rules

1. **Key:** `(client_id, sha256(bytes))`, enforced by a unique constraint (not only a pre-check).
2. **Same bytes again in the same workspace** → the upload response returns the existing `document_id` with
   `duplicate: true`; no new row, no new job, no extra chunks, so search can never return the same passage twice from a
   duplicate. A concurrent identical upload that loses the race hits the constraint, rolls back and returns the winner.
3. **Same filename, different bytes** → a new document (the name is never part of the key).
4. **Same bytes in another workspace or firm** → a separate document (workspaces never share data or files).
5. A different encoding of the same content (PNG vs JPEG, re-saved PDF) is *not* a duplicate by design.

## Demonstrations (all automated)

| Behaviour | Test |
|---|---|
| Transient failure, retried, ends Ready, no duplicates | `test_documents.py::test_transient_failure_retries_then_succeeds_without_duplicates` |
| Retry limit: always-failing handler runs exactly 3 times, then Failed at `extract` with the error | `test_jobs.py::test_retry_limit_is_enforced_not_infinite` |
| Failure in `index` is reported as `index`, not `extract` | `test_jobs.py::test_failure_in_index_stage_is_reported_as_index` |
| Partial write then re-run leaves no duplicates | `test_jobs.py::test_extract_is_idempotent_after_partial_write`, `test_indexing.py::test_ready_means_searchable_and_retry_does_not_duplicate` |
| Crashed worker's job is requeued | `test_jobs.py::test_stale_running_job_is_requeued_after_worker_crash` |
| A busy firm cannot starve another | `test_jobs.py::test_busy_firm_cannot_starve_another_firm` |
| Bad file fails alone | `test_documents.py::test_corrupt_pdf_fails_in_extract_without_blocking_others`, eval `duplicates_and_failures` |
| Duplicates | `test_documents.py::test_duplicate_bytes_same_workspace_no_duplicate_record`, `test_same_filename_different_bytes_is_a_new_document`, `test_same_bytes_in_another_workspace_is_separate` |
| Manual retry of a failed document | `test_documents.py::test_retry_failed_document` |
| Not searchable until Ready | `test_search.py::test_documents_are_not_searchable_until_ready` |

`SIMULATE_TRANSIENT_MARKER` (env/setting) is the demo hook: a file whose name contains the marker fails once with a
`TransientError` and succeeds on the retry.
