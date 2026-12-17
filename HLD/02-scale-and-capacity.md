# 2. Scale and capacity

The prototype runs on free tiers. This document states the assumptions the design is meant for and how it would be
operated. Figures marked *measured* come from this repository's fixtures on a laptop CPU; the rest are planning
assumptions and should be replaced by real telemetry.

## Assumptions (production target)

| Quantity | Assumption | Derivation |
|---|---|---|
| Firms / accountants | 800 firms, 5,000 accountants | ~6 accountants per firm |
| Client workspaces | ~20,000 | ~25 per firm |
| Active users | 2,000 per day, 1,000 concurrent at peak | 40% daily activity |
| Document inflow | 30,000 documents/day average, ~150,000 pages/day | ~6 uploads per accountant per day, ~5 pages each |
| Peak inflow | 5× the average (month-end / GST filing days) | 750,000 pages/day, packed into ~8 working hours |
| Pages needing OCR | 30% | the rest have a PDF text layer (0.05–0.2 s/page, *measured*) |
| OCR cost | 5–12 s per page per core (*measured*; handwritten register ~25 s) | Tesseract at 300 dpi, two passes |
| Queries | 40,000/day (20 per active user), peak ~7 qps | 5× average over 8 hours |
| Chunks per page | ~12 (*measured*: 24-page agreement → 287 chunks) | clauses plus one chunk per table row |

### What that implies

| Resource | Average | Peak | Plan |
|---|---|---|---|
| OCR throughput | 45k pages/day ≈ 1.6 pages/s ⇒ ~13 cores | 225k pages/day ≈ 7.8 pages/s ⇒ ~60 cores | OCR worker pool of 16 baseline, autoscale to ~64; a peak day drains within hours instead of failing |
| Text-layer extraction | trivial (a few cores) | trivial | shares the light worker pool |
| Embedding | 1.8M chunks/day ≈ 20/s, ~15 ms/chunk batched on CPU ⇒ ~1 core | 5× | light pool, batched |
| Query path | ~1.4 qps | ~7 qps | one embedding (~20 ms) + two indexed queries (tens of ms): 3 small API replicas for availability, not capacity |
| Index storage | ~3.5 KB per chunk (384 float4 = 1.5 KB + text + index) ⇒ ~6 GB/day | 5× | see trade-offs: this is the dominant long-term cost |

## What scales separately

1. **API** (stateless): scale on request latency/CPU. Cheap; mostly I/O.
2. **Light workers** (text-layer extraction, indexing, embeddings): small, scale on queue age.
3. **OCR workers**: the expensive pool, scale on OCR queue depth. Separate queue/worker class so a flood of scans can
   never delay text-PDF documents or indexing (`jobs.stage` is already the routing key; a `kind=ocr` queue is the
   next step, today one pool serves both).
4. **Database**: vertical first; then a read replica for search; then partition `chunks` by `firm_id` hash. HNSW is
   per-partition, so a firm's queries touch a small index.
5. **File storage**: object storage scales independently; content-addressed keys make duplicates free.

## Signals: how I would know it is going wrong

| Signal | Source | Alert / action |
|---|---|---|
| **Queue depth** by stage and by firm | `jobs` where `state='queued'` | sustained growth ⇒ scale workers |
| **Oldest queued job age** (p100) | `now() - min(next_run_at)` | > 5 min for text docs, > 30 min for OCR ⇒ page on-call; it is the best single backlog signal |
| Job duration p50/p95 per stage and method | `locked_at` → completion | OCR p95 drift ⇒ bad inputs or CPU starvation |
| Failure rate by `failed_stage` | `documents.failed_stage` | spike in `extract` ⇒ OCR dependency; spike in `index` ⇒ embedding dependency |
| Retries/attempts distribution | `jobs.attempts` | many second attempts ⇒ flaky dependency before it becomes failures |
| Stale-job recoveries | worker log "requeued N stale jobs" | non-zero ⇒ workers dying (OOM, deploys) |
| Search latency p50/p95, split embed / vector / keyword | API timing | p95 > 500 ms ⇒ check HNSW `ef_search`, bloat, replica lag |
| **Not-found rate** and cache hit rate | chat responses / `answer_cache.hits` | a jump in not-found after a deploy ⇒ retrieval regression; run `eval/run_eval.py` |
| Per-firm running jobs | `jobs` where `state='running'` group by firm | confirms the fairness cap holds |

The prototype already stores everything these need (states, attempts, timestamps, errors, `hits`); exposing them is a
metrics endpoint plus dashboards, not a redesign.

## Bounding OCR so one firm cannot starve the others

Implemented in the prototype:

* **Per-firm concurrency cap:** a firm with `PER_FIRM_MAX_RUNNING_JOBS` (2) running jobs is skipped when claiming.
* **Least-busy firm first:** queued jobs are ordered by how many jobs their firm is already running, then by due time.
  A firm that uploads 500 scans does not delay a firm that uploads one.
* **Per-document limits:** 20 MB, 100 pages, at most 40 OCR pages per document, 90 s OCR timeout per page-pass; larger
  inputs fail fast with a clear reason (`PermanentError`) instead of occupying a worker.
* **Per-workspace limits:** at most 50 PDFs and 50 images per client workspace; at most 50 files per upload batch.
* **Bounded retries:** 3 attempts with exponential backoff (2 s, 4 s); then *Failed* with the stage and error.

Production additions: a per-firm daily OCR page budget with priority for small/interactive uploads, and a separate OCR
queue (see above).

## When a dependency is slow or unavailable

| Dependency | Behaviour today | Production hardening |
|---|---|---|
| **Tesseract missing or timing out** | `TransientError` ⇒ retried with backoff, then *Failed at extract*. Text-layer PDFs are unaffected. Pages are never silently skipped: an unreadable page is reported, not guessed | health-gate the OCR pool, circuit-break, alert on `extract` failure rate |
| **Embedding model unavailable** | the `index` stage fails (retried, then *Failed at index*); the extraction is kept, so *Retry* re-runs only indexing, and the document is not searchable (never half-indexed) | keep a warm model per worker; fall back to keyword-only retrieval (full-text index already exists) while degraded |
| **Database slow/unreachable** | API returns 5xx; worker loop logs and sleeps (never dies); queued jobs are rows, so nothing is lost | managed HA Postgres, pooled connections (Neon pooler is used) |
| **Worker crash mid-job** | the transaction rolls back; the job is `running` until `JOB_STALE_SECONDS` (600), then requeued automatically (or failed if attempts are exhausted) | shorter heartbeat-based leases |
| **Vision model for handwriting (future)** | not used: handwriting is flagged for human review with a bounding box and an unverified guess kept out of the transcript | invoke only for flagged regions, with a per-firm budget, timeouts and the same retry policy |

## Shared-resource limits (summary)

| Resource | Limit |
|---|---|
| Upload | 20 MB/file, 50 files/batch, PDF/PNG/JPEG only (sniffed from bytes) |
| Document | 100 pages, 40 OCR pages |
| Workspace | 50 PDFs + 50 images |
| Concurrency | 2 running jobs per firm, least-busy-first |
| Retries | 3 attempts, exponential backoff, then Failed |
| Chat | question ≤ 1,000 chars, top-8 evidence chunks, cache TTL 15 min |
