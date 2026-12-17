# 3. Trade-offs, cost and limitations

## Storage and indexing

| Decision | Chosen | Alternative | Why / cost |
|---|---|---|---|
| Vector store | **pgvector inside Postgres** (HNSW, cosine) | dedicated vector DB | One transactional store means "Ready ⇔ chunks committed" is a single commit, tenant filters are plain SQL, and there is one thing to run. Cost: vector memory competes with OLTP; at the target scale partition by firm and/or move search to a replica |
| Keyword search | Postgres `tsvector` + GIN, generated column | external search engine | Exact numbers, ids and clause numbers match lexically even when embeddings blur them. Free with the database |
| Fusion | reciprocal-rank fusion of the two lists | learned re-ranker | no training, robust, explainable. A cross-encoder re-ranker is the next quality step |
| Chunk unit | one clause / one table row / one summary row / one party role | fixed-size windows | A rule buried on page 13 is its own passage carrying its section path, so it is found by meaning *and* heading, and only that passage plus its parent path is returned, never the whole agreement. Cost: many small chunks (≈12/page) |
| Vector size | 384-d float32 (1.5 KB) | `halfvec` (0.75 KB), or no vector for table rows | The biggest storage lever. Table rows are a third of the 24-page agreement's chunks (96 of 287, *measured*) and most of a register, and are mostly looked up lexically; embedding only prose and keeping rows keyword-only would cut vector storage substantially (to be measured on real traffic) |
| File storage | content-addressed (`firm/client/sha256`) | per-upload paths | free exact dedupe and idempotent rewrite after retries |
| Queue | Postgres table, `FOR UPDATE SKIP LOCKED` | Redis/SQS | transactional with the data (handler output and job completion commit together), nothing extra to run. Limit: polling, and the database is the bottleneck above roughly a few hundred jobs/s; move to a broker then |

## Models and cost

| Decision | Chosen | Cost trade-off |
|---|---|---|
| OCR | Tesseract on CPU, with page-level routing (text layer first) | $0 licence, ~5–12 s/page/core. Weak on script handwriting. A managed OCR/vision model is more accurate but charges per page and adds a slow external dependency, so it is reserved for flagged regions |
| Embeddings | local `bge-small-en-v1.5` (ONNX, CPU) | $0 per call, ~130 MB model, ~15 ms/chunk batched. API embeddings would add per-token cost and an outage dependency |
| Answering | **extractive** (sentences copied from the best passage) | $0 per question and no hallucination; less fluent and cannot combine facts from several places. A generative model can be added behind the same gate (retrieved passages only, citations required) |
| Cache | per-workspace answer cache, 15 min TTL, invalidated by `index_version` | saves an embedding + two queries for repeat questions; staleness is impossible across index updates because the key changes |
| Database | Neon (scale-to-zero) | cheap when idle; a cold start adds latency to the first request |

## Correctness choices worth defending

* **Reconciliation reports, never corrects.** Totals, subtotals and row arithmetic are recomputed; a disagreement is a
  warning with the displayed value kept and a `suggested` value that is never applied. A missing value is `null`, not 0.
* **Specific beats generic.** A clause that only says it "overrides the standard shipment deadline" is not treated as
  being about standard shipments; and when cited passages state different values the answer says so and why it chose the
  first (e.g. "it states that it overrides the general rule").
* **Honest no-answer.** A question is answered only if a passage covers enough of its terms (≥ 2 for multi-term
  questions), is semantically close, and holds a sentence that states a value when one is asked for. "It does not
  state the filing deadline" is a disclaimer, not an answer.
* **Roles are not guessed.** Seller, bill-to, ship-to, manufacturer and GST registrant are separate passages taken from
  box labels; a role the document does not establish is absent, and a missing GSTIN is reported as "not stated".

## Known limitations (and what I would do next)

1. **Handwriting.** Tesseract cannot reliably read script handwriting. The system never invents it: it flags the region
   (page + box + unverified guess outside the transcript) for review. **Next: a vision model for flagged regions only**,
   with a budget, timeout and the existing retry policy. This is the limitation I would address first.
2. **Mixed text-layer + image pages** use the text layer only; text inside an embedded image is not read.
3. **Layout rules** target label/box-style invoices and header-anchored tables; a very different layout may need new
   rules (a layout model is the long-term answer). Unfamiliar layouts are covered by tests with a synthetic invoice in a
   different column order.
4. **Extractive answers** cannot add up numbers across documents or phrase fluent summaries.
5. **Register sections.** The 173-row register is extracted completely as table rows (checked: 173 rows, 12 columns,
   7 pages), but its credit/amendment sections and multiple tax lines per invoice are not modelled as separate structured
   entities, and the register is not reconciled against the invoices it summarises.
6. **OCR and light work share one worker pool** today (see scaling plan).
7. **Files live on the server disk** in the prototype; production needs object storage.
8. **Uploads are scanned only for type/size**, not for malware.
