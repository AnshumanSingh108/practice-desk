# 7. Search, answer gate and cache

Code: `backend/app/indexing/{chunker,embedder}.py`, `backend/app/search/{retrieve,answer,cache,router,terms}.py`.

## Chunking (index stage)

| Input | Chunk |
|---|---|
| Clause-numbered text (≥ 3 clause headings such as `13.2 …`) | one chunk per clause, `kind=clause`, with `section_path`; split into ≤ 800-character sentence windows if long (cross-references such as "in Section 01." do not end a sentence, and a wrapped "…in Section / 01. An incident…" is not a new heading) |
| Other text | one chunk per text block |
| Table | one chunk per row: `Header: value \| Header: value`, carrying the surrounding section path |
| Summary rows | `Total: 112406.80` |
| Invoice | one `invoice_summary` (vendor, number, date, total, references) |
| Parties | **one `party` chunk per role** (seller, bill-to, ship-to, manufacturer, GST registrant); a missing GSTIN reads "not stated on the document" |
| Excluded | repeated page furniture (lines in the top/bottom 7% repeated across pages), so they never rank |

Result on the 24-page agreement: 287 chunks (191 clause chunks, 96 table rows); the 14-day rule is exactly one chunk,
`13.2`, page 13.

## Retrieval

```
query ──embed──▶ vector top-40 (HNSW, cosine)  ┐
      └─terms──▶ full-text top-40 (tsvector OR) ┴─▶ reciprocal-rank fusion (k=60) ─▶ top-8
```
Both lists are restricted by `chunks.client_id = :c AND documents.client_id = :c AND documents.status = 'ready'`
(optionally `AND chunks.document_id = :d`). On SQLite (tests) the same logic runs in Python.

## Answer gate (decides "Not found")

Candidates are re-ranked by `term coverage + cosine similarity + 2 × fused score`, where term coverage is computed on the
chunk's *own* text — a sentence that only says it "overrides the standard shipment deadline" does not count as being
about standard shipments. A candidate is dropped unless all hold:

1. it contains ≥ `MIN_TERM_COVERAGE` (0.5) of the question's content terms;
2. with the real embedding model, cosine similarity ≥ `MIN_SIMILARITY` (0.5);
3. it has a sentence that matches ≥ max(⌈0.4·terms⌉, min(2, terms)) of the terms (one shared word is not evidence),
   is not a disclaimer ("does not", "are not", "cannot", …) and, for how-many/when/how-much/deadline questions,
   **contains a number**.

The first candidate that passes provides the answer (its 1–2 best sentences, plus a following sentence that states an
override/exception). Up to two corroborating passages from *other pages/documents* are added as citations. If none pass:
`found=false`, no citations.

**Conflicts.** If the cited passages state different durations or amounts, the response carries a `note` naming them and
saying why the first one was chosen ("it states that it overrides the general rule", otherwise "closest match").

## Cache (repeat-query reuse)

* **What is reused:** the full computed answer (embedding + two index queries + gate + citations).
* **Key:** `sha256(firm_id | client_id | index_version | embedding model | answer-logic version | document scope or "*" | normalised question)`.
  Normalisation lower-cases, strips punctuation and collapses whitespace, so `" WHAT … ?"` hits the same entry.
* **Scope:** per client workspace and per document scope; never shared across clients or firms. The access check runs
  *before* the lookup and a hit is re-verified against `row.client_id`.
* **Lifetime:** `CACHE_TTL_SECONDS` (900); one row per distinct key, overwritten on refresh; `hits` counts reuse.
* **Telling reuse from fresh:** the response carries `cached: true|false`; the UI shows a "cached" tag.
* **Invalidation / bypass:**

| Event | Mechanism |
|---|---|
| A document becomes searchable (or is re-indexed) | `clients.index_version` is incremented in the same commit ⇒ old keys are unreachable |
| Embedding model or answer logic changes | model id / `ANSWER_LOGIC_VERSION` are in the key |
| Different document filter | scope is in the key |
| Time | TTL |
| Failed or processing documents | do not change `index_version`, and were never searchable, so cached answers stay correct |

Not yet handled (no delete feature exists): document deletion must also bump `index_version`.

Tests: `test_search.py::test_cache_hits_then_new_document_invalidates`, `::test_same_question_in_another_workspace_…`,
`::test_question_can_be_scoped_to_one_document`; eval `cache_is_scoped_and_invalidated`.
