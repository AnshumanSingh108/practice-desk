# Evaluation results (fastembed embeddings)

**16/16 checks passed**

| Check | Result | Evidence |
|---|---|---|
| buried_clause — A rule buried on page 13 of a 24-page agreement is found and cited | PASS | answer='13.2 Operative requirement The parties agree that for a delayed temperature-controlled shipment, a remedy requ' cite=02_vendor_agreement_24_pages.pdf p.13 clause=13.2 |
| specific_beats_generic — The same agreement's generic 30-day rule answers a standard-shipment question, not the 14-day one | PASS | answer='1.2 Operative requirement The parties agree that standard-delay remedy requests must be received within 30 cal' cite p.1 |
| distractor_not_an_answer — A notice that explicitly does not state the deadline is not treated as the answer | PASS | found=False answer='Not found in the documents uploaded for this client.' |
| honest_not_found — Questions the documents cannot answer return 'Not found' with no citations | PASS | all 4 unanswerable questions refused |
| tenant_isolation — Other firms, unassigned accountants and anonymous callers cannot reach a workspace by any route | PASS | no route leaked (30+ requests) |
| no_cross_client_answers — The same question in a workspace without the agreement is not answered and not served from cache | PASS | found=False cached=False cedar_citations=0 |
| reconciliation — Totals are checked, not trusted: a mismatch is reported (never silently fixed) and a clean invoice stays clean | PASS | steel: total 112406.80, 30 rows, warnings=['gstin_format_invalid']; timber scan: ['missing_value', 'total_mismatch', 'gstin_format_invalid']; scanned png: ['total_mismatch'] |
| credit_note_and_references — A credit note keeps its negative total and its link to the original invoice | PASS | type=credit_note total=-2102.76 refs='Document series TRAINING / NO LIVE REGISTRY PO / Original invoice RM-071 Ack / shipment DE' |
| multi_page_register — A 7-page, 12-column GST register yields every row (173) with no page dropped | PASS | rows per page=[25, 25, 25, 25, 25, 25, 23] columns=[12] |
| citations_verifiable — Every cited value points at a real page, a valid box, and text that is actually on that page | PASS | 14 documents checked, 0 bad citations [] |
| ocr_and_recovery — Rotated/scanned images are read; handwriting is flagged, never invented; a mangled ID is repaired but marked for review | PASS | rotated jpg: ready, 16 rows; registration GSTIN 05DEMOX0105A1ZX (page showed 'OODEMOXO105A12x%', review=True); timber handwriting: 2 flag(s) with box, guess kept out of transcript |
| duplicates_and_failures — Duplicates collapse to one document; a corrupted file fails visibly at the right stage with bounded retries | PASS | duplicate->same id=True; corrupted: failed at extract after 1 attempt(s), not searchable=True |
| cache_is_scoped_and_invalidated — Repeat questions hit the cache; a newly indexed document invalidates it | PASS | repeat cached=True; after indexing a new document cached=False |
| steel_question_per_workspace — The same steel question in two client workspaces gives different, correctly cited answers | PASS | Juniper: 'invoice; vendor Northforge Steelworks; number NST-441; date 2026-12-02; total 112406.80; D' / Meridian: 'invoice; vendor Rivetlane Metals Distribution; number RM-071; date 2026-12-02; total 10228' |
| parties_kept_separate — Seller, bill-to and manufacturer are answered separately; an unestablished relationship is not inferred | PASS | seller='Seller on invoice RM-071 (vendor on the invoice: Rivetlane M' manufacturer='Manufacturer on invoice RM-071 (vendor on the invoice: Rivet' bill_to='Bill-to party (customer billed) on invoice RM-071 (vendor on' car |
| document_scope_and_conflict — A question can target one document; passages that differ are shown with an explanation | PASS | notice-only found=False; note='Other passages state different values: p.1 (30 calendar days). The first citation is used because it states that it overrides the general ru' |
