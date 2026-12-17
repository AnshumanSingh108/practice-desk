# Evaluation

`run_eval.py` runs the real system end to end on the demo documents in `../fixtures/` and checks 16 behaviours.
It uses the real API in-process with a throw-away SQLite database and storage folder (it never touches Neon), uploads
every fixture through the public upload endpoint, lets the real worker run (text layer, OCR, indexing), then asks.

```
cd backend
./.venv/Scripts/python.exe ../eval/run_eval.py              # real embedding model (first run downloads ~130 MB)
./.venv/Scripts/python.exe ../eval/run_eval.py --backend hash   # offline stand-in embeddings
./.venv/Scripts/python.exe ../eval/run_eval.py --only tenant_isolation
```
Takes about 2 minutes (mostly OCR). Writes `results.json` and `results.md`; exit code is non-zero if any check fails.

| Check | What it proves |
|---|---|
| buried_clause | the 14-day rule on page 13 of the 24-page agreement is found and cited (page + box + clause) |
| specific_beats_generic | a standard-shipment question gets the 30-day rule, not the 14-day override |
| distractor_not_an_answer | a notice that says it does not state the deadline is not used as the answer |
| honest_not_found | four unanswerable questions return "Not found" with no citations |
| tenant_isolation | 30+ requests from another firm, an unassigned accountant, a client user and anonymous callers never reach a workspace (404/401); chats are private |
| no_cross_client_answers | the same question in a workspace without the agreement is not answered and not served from cache |
| reconciliation | a clean invoice stays clean; mismatched totals are reported, not silently corrected |
| credit_note_and_references | negative total kept; link to the original invoice captured |
| multi_page_register | a 7-page, 12-column register yields all 173 rows |
| citations_verifiable | every cited value has a real page, a valid box and text that is on that page (14 documents) |
| ocr_and_recovery | rotated/scanned images are read; handwriting is flagged and not invented; a mangled GSTIN is repaired but marked for review |
| duplicates_and_failures | duplicate upload returns the same document; corrupted PDF fails at `extract` after bounded attempts and is not searchable |
| cache_is_scoped_and_invalidated | repeat question is a cache hit; indexing a new document invalidates it |
| steel_question_per_workspace | the same steel question in Juniper and Meridian gives different answers, each citing its own workspace's invoice |
| parties_kept_separate | seller, manufacturer and bill-to are answered from separate passages; the GSTIN of a party the documents never mention is not answered |
| document_scope_and_conflict | a question can target one document; passages with different values are shown with an explanation |

The unit/integration tests (`backend/tests`, 76 tests) cover the same areas at a finer grain and run with the hash embedder.
The checks are deliberately written against behaviour a reviewer would care about, not against implementation details.
**Found by this eval:** "Who is the CEO of the vendor?" was answered with the page-1 title line because the single word "vendor" matched. The answer gate now requires at least two matching terms for multi-term questions (regression test added).
