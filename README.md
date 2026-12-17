# Practice Desk

Multi-tenant document intelligence for accounting practices (UBI SDE take-home). Accounting firms upload client
documents; the system extracts them page by page with evidence, and answers plain-language questions with citations that
open the original page, or says "Not found" when the documents do not say.

**Live demo:** _filled in at deployment (Step 9)_ · **Design:** [HLD/](HLD/README.md) · [LLD/](LLD/README.md) · **Checks:** [eval/](eval/README.md)

## What it does
- **Tenancy:** firm → client workspaces → members. Owners/admins see all clients in their firm; accountants and client users see only assigned ones. Another firm or an unassigned member gets 404 on every route (enforced server-side in one module).
- **Uploads:** PDF/PNG/JPEG, many files per request, acknowledged immediately (202) and processed in the background with visible status (Queued → Processing → Ready / Failed, with the failed stage). Exact-byte dedupe per workspace, bounded retries with backoff, restart-safe job queue, per-firm fairness.
- **Extraction:** per page, text layer first, Tesseract OCR for scans; tables, invoice fields, reconciliation of totals (reported, never silently fixed), GSTIN checks, handwriting flagged for review; every value cites document, page and box.
- **Search/chat:** hybrid vector + keyword retrieval limited to the workspace's *Ready* documents (or one chosen document); clause-level passages with parent section; extractive answers with citations; honest "Not found"; conflicting passages explained; per-workspace answer cache invalidated when the index changes.
- **UI:** login, client switcher, upload with live status, extraction viewer with highlighted citations, chat.

## Layout
- `backend/` FastAPI API + worker (modules: auth, tenancy, documents, jobs, extraction, indexing, search)
- `frontend/` React + Vite UI
- `eval/` 16 repeatable end-to-end checks; `fixtures/` the synthetic demo documents
- `scripts/` seed and utility scripts
- `HLD/`, `LLD/` design documents

## Run locally (Neon Postgres, no Docker needed)
```
cp .env.example .env             # put your Neon DATABASE_URL and a SECRET_KEY in .env (see .env.example)
cd backend
python -m venv .venv && .venv/Scripts/pip install -r requirements.txt   # Windows; use .venv/bin on Linux/macOS
alembic upgrade head             # create tables (needs the pgvector extension; Neon supports it)
python ../scripts/seed_demo.py   # demo firms/users/clients
uvicorn app.main:app --reload    # API on :8000 (docs at /docs); add RUN_WORKER_IN_API=true to process uploads in-process
python -m app.worker             # ...or run the worker as its own process
cd ../frontend && npm install && npm run dev    # UI on :5173, proxies /api to :8000
```
Install **Tesseract** (system package, not pip) for scanned documents; text-layer PDFs work without it. On Windows it is auto-discovered, or set `TESSERACT_CMD`.
The first search/indexing run downloads the ~130 MB embedding model (`EMBEDDING_BACKEND=hash` skips it for offline use).
Docker alternative: `docker compose up --build` (provided, not exercised by the tests).
Demo accounts (synthetic, one shared demo password): see `backend/app/seed.py`. Two firms (Northwind Associates, Harbor & Co); Northwind has two clients (Juniper Transit, Meridian Venue Works) and an unassigned accountant, which is what the access demos use.

## Tests and evaluation
```
cd backend && .venv/Scripts/python -m pytest -q                  # 76 tests, ~90 s (hash embeddings, SQLite)
cd backend && .venv/Scripts/python ../eval/run_eval.py          # 16 end-to-end checks with the real embedding model, ~2 min
```
Eval results (input, expected, observed, notes): [eval/results.md](eval/results.md), described in [eval/README.md](eval/README.md).

## Reviewer walkthrough (maps to the brief's demo list)
1. **Selectable-text + scanned invoice:** sign in as an owner/accountant, open *Juniper Transit*, upload `01_steel_tax_invoice.pdf` and `02_timber_handwritten_scan.pdf` (or the PNG in `04_OCR_And_Recovery`). *Open* shows rows, displayed total, the reconciliation warning for the scan, and handwritten notes as flagged regions with a box (never inserted into the transcript).
2. **Long agreement:** in *Cedar Fulfilment* upload the 24-page agreement and the notice; *Ask*: "What is the deadline to file a remedy request for a delayed cold-chain shipment?" → clause 13.2, page 13, 14 days, with the 30-day general rule shown as a conflicting passage with an explanation. "What is the penalty for a data breach?" → *Not found*.
3. **Processing while querying / dedupe / bad file:** upload several files, keep chatting (older documents stay searchable); the new one appears when Ready; upload the same file again → "already uploaded", no new hit; `corrupted_invoice_expected_failure.pdf` fails at *extract* without affecting the rest, and *Retry* is offered.
4. **Evaluation:** `eval/run_eval.py`, including the repeat-query reuse check (`cache_is_scoped_and_invalidated`).
5. **Isolation:** the same steel question in Juniper vs Meridian cites each workspace's own invoice (`steel_question_per_workspace`); an unassigned member of the same firm and a member of the other firm get 404 (`tenant_isolation`); firms process independently (`test_busy_firm_cannot_starve_another_firm`).

## Tools, libraries and services relied on (disclosure)
- **Runtime:** Python 3.13, FastAPI, SQLAlchemy, Alembic, psycopg, PyJWT, bcrypt; React 18 + Vite.
- **Extraction:** PyMuPDF (PDF text and rendering), Pillow + NumPy (image handling, deskew), **Tesseract OCR** via pytesseract (open source, local).
- **Retrieval:** **pgvector** and Postgres full-text on Neon; **fastembed** running the open **BAAI/bge-small-en-v1.5** model locally (downloaded from Hugging Face on first use).
- **Hosting/services:** **Neon** (managed Postgres). No LLM or other paid API is called at runtime; answers are extractive.
- **AI assistance:** this code was written with the help of an AI coding assistant (Claude Code), reviewed and tested by me.
- No secrets are committed; `.env*` files are git-ignored and `.env.example` has placeholders only. Uploaded content is treated as data and is never executed or interpreted as instructions.

## Known limitations
The one I would address first: **handwriting**. Tesseract cannot reliably read script handwriting, so it is flagged for human review with a box instead of being transcribed; a vision model applied only to flagged regions (with a budget, timeout and the existing retry policy) is the next step. Others: mixed text-layer + image pages use only the text layer; layout rules target label/box-style invoices; extractive answers cannot combine facts across passages; the register's credit/amendment sections and multi-line taxes are extracted as table rows rather than modelled entities; OCR and light jobs share one worker pool; no delete/retention feature; uploads on local disk in the prototype. Details and scaling plan: [HLD/03-tradeoffs-and-cost.md](HLD/03-tradeoffs-and-cost.md).

## Implementation notes
What each part does and why. Formal designs are in [HLD/](HLD/README.md) and [LLD/](LLD/README.md).

### Uploads and background jobs
- `POST /api/clients/{id}/documents` (multipart, many files): returns **202** and a document id per file at once; the worker does the rest.
  Per-file problems (`unsupported_type`, `empty`, `too_large`, `workspace_limit`) are reported per file and never fail the batch.
- `GET /api/clients/{id}/documents`, `GET /api/documents/{id}` (status, `failed_stage`, error, per-stage job attempts), `POST /api/documents/{id}/retry`.
- **Input limits** (`config.py`): PDF/PNG/JPEG only, type sniffed from bytes; 20 MB per file; 100 pages per PDF; 50 files per batch; 50 PDFs and 50 images per workspace.
- **Dedupe:** unique `(client_id, sha256)`. Same bytes again in a workspace returns the existing id (`duplicate: true`); same name with new bytes is a new document; same bytes in another workspace is a separate document.
- **Status:** `queued -> processing -> ready | failed`. A document is `ready` only after its *index* stage commits. `failed_stage` says whether extraction or indexing failed.
- **Retries:** transient errors back off exponentially, max 3 attempts (`JOB_MAX_ATTEMPTS`); permanent errors (corrupt PDF) fail at once. Manual retry reruns only the failed stage.
- **Idempotency:** each stage deletes its own earlier output, then writes; output and job completion commit in one transaction.
- **Restart safety:** queue and state live in Postgres. A job stuck `running` past `JOB_STALE_SECONDS` (600) is requeued by the worker sweep. Uploaded files are content-addressed on disk (`STORAGE_DIR`; local disk for now, so use a persistent volume or object storage when deploying).
- **Fairness:** the claim query runs the least-busy firm first and caps a firm at `PER_FIRM_MAX_RUNNING_JOBS` (2) concurrent jobs.
- Run the worker: `python -m app.worker`, or set `RUN_WORKER_IN_API=true` to run it inside the API process (free-tier hosting).
- Demo hook: `SIMULATE_TRANSIENT_MARKER=flaky` makes files whose name contains `flaky` fail once transiently, then recover on retry.

### Extraction
Pipeline per page (`backend/app/extraction/`): the cheapest reliable path, then one shared layout + parser.
| Page type | Path | External step |
|---|---|---|
| Clean PDF text layer | words + exact boxes straight from the PDF (PyMuPDF) | none |
| Dense tables | same words -> header-anchored table finder, XY-cut reading order, label/amount summary rows | none |
| Scans, photos, image-only PDF pages | render 300 dpi -> pick rotation (0/90/180/270 by OCR yield) -> deskew -> Tesseract | **Tesseract**, local process |
| Handwriting (blue ink) | isolate ink by colour, paint it out of the print image, OCR each line/cell region alone | Tesseract |

- **Routing is per page**, so a mixed PDF (digital cover + photographed register) uses both paths.
- **External step / failures:** Tesseract is invoked only for pages with no usable text layer and for PNG/JPEG. Engine missing or a call
  slower than `OCR_TIMEOUT_SECONDS` -> *transient* (retried with backoff, then the document fails at the **extract** stage; fix and `POST .../retry`).
  Unreadable/encrypted PDF, undecodable image, >100 pages, >40 scanned pages -> *permanent* (fails at once, no retries).
- **Reading order & tables:** two-column boxes are read box by box, headings stay with their box, tables keep header -> row -> cell, wrapped
  cells are rejoined, summary rows keep label with amount. Multi-page tables/summaries are merged by the invoice parser.
- **Invoices:** vendor, invoice number, date, currency, parties (seller / bill-to / ship-to / manufacturer / registrant, each with GSTIN),
  line items (description, quantity, unit price, amount, plus SKU/HSN/GST), summary lines, displayed total. Roles come from box labels, not position.
  Missing values are `null` (never 0); a derivable value is offered as `suggested`, never applied.
- **Reconciliation (reported, never corrected):** rows vs printed subtotal, per-page subtotals, subtotal + taxes + charges vs displayed total,
  quantity x unit price vs amount. Each is a `warnings[]` entry with the numbers.
- **Identifiers:** GSTINs get a format check. OCR confusions (O/0, S/5, 'x%'/'ZX') are repaired only if the result passes the strict GSTIN structure;
  the original text stays in `raw`, the field is `needs_review`, and the change is logged in the page `notes`.
- **Handwriting:** accepted into the transcript only when Tesseract is confident *and* every token is word-shaped. Otherwise it is a `handwritten`
  flag with a box and an unverified `text` guess that is **not** in the transcript; non-text marks are `illegible` flags. Low-confidence print words are `low_confidence_ocr` flags.
- **Citations:** every field has `source {document_id, page (1-based), bbox [x0,y0,x1,y1] in 0..1, text anchor}`; `validate_sources()` checks every one (page exists, box valid, anchor occurs on that page) and the tests require zero failures.
- **API:** `GET /api/documents/{id}/extraction[?include=words][&download=true]` (JSON export), `GET .../pages/{n}`,
  `GET .../pages/{n}/image?highlight=x0,y0,x1,y1&crop=true` (OCR pages serve the exact upright image the OCR read, so boxes line up). Schema: `backend/app/extraction/schema.py`.
- **Limitations:** Tesseract cannot read script handwriting reliably (it is flagged, not guessed); a vision model is the intended upgrade for that single step.
  Pages that mix a text layer with large embedded images use the text layer only. Layout rules target label/box style invoices; unfamiliar layouts degrade to fewer fields + `field_not_found`, not wrong ones.
  OCR costs ~5-12 s per scanned page; the handwriting-heavy register page takes ~25 s.

Tests that use the demo files read them from `fixtures/` (override with `FIXTURES_DIR`) and skip if absent; OCR tests skip if Tesseract is not installed.

### Indexing
After extraction, the `index` job turns the stored extraction into searchable **chunks** (`chunks` table). A document becomes `ready` only when this commits.

| Content | Chunk |
|---|---|
| Clause-numbered text (agreements) | one chunk per clause, with its section path, e.g. `Vendor Service Agreement > 13. Schedule C... > 13.2 Operative requirement`; page range kept when a clause crosses a page; long clauses split at sentence boundaries |
| Other text | one chunk per text block |
| Table | one chunk per row, `Header: value \| Header: value` |
| Summary rows, invoice header | one chunk each (`Total: ...`; vendor/number/date/total/parties/references) |

- Repeated running headers/footers ("Page 7 of 24", banners) are excluded from chunks; they stay in the transcription.
- Every chunk stores `page_start/page_end` and a `bbox`, so a hit can be cited and highlighted.
- Embeddings: local `BAAI/bge-small-en-v1.5` (384-d, via fastembed, no API key; ~130 MB downloaded on first use). `EMBEDDING_BACKEND=hash` selects a deterministic offline stand-in used by the tests. The model name is stored per chunk.
- Postgres: pgvector column + HNSW index, and a generated `tsvector` + GIN index for keyword search (Step 5 combines both).
- Retries rewrite the document's chunks (never duplicate). Each time a document becomes searchable the workspace's `index_version` is bumped; the Step 5 answer cache is keyed on it.
- Checked on Neon with the real model: the question "deadline to file a remedy request for a delayed cold-chain shipment" ranks clause 13.2 (page 13) first, above the 30-day decoy clauses.

### Search and chat
`POST /api/clients/{id}/chat {question, session_id?}` answers from that client's documents only; `GET /api/clients/{id}/search?q=` returns the ranked evidence; `GET .../chat/sessions[/{sid}]` lists and replays the caller's own conversations.

- **Hybrid retrieval**: pgvector similarity + Postgres full-text, fused by reciprocal rank, restricted to the workspace and to documents with status `ready`.
- **Extractive answers, no generative model**: an answer is one or two sentences copied from the best chunk, so nothing can be invented. Each answer has citations (document, page, bbox, clause, quote).
- **Honest "Not found"**: no answer when no chunk covers enough of the question's terms (`MIN_TERM_COVERAGE`), when the best chunk is not close enough (`MIN_SIMILARITY`, real model), or when the only matching sentences are disclaimers ("it does not state the filing deadline") or don't state a value for a how-many/when/how-much question. Then `found=false` with no citations.
- **Specific beats generic**: a clause that merely says it "overrides the standard shipment deadline" is not treated as being about standard shipments. On the demo agreement the cold-chain question returns 14 days (13.2, page 13) and the standard-shipment question returns 30 days (1.2, page 1).
- **Cache**: key = firm, client, `index_version`, embedding model, answer-logic version, normalised question; TTL `CACHE_TTL_SECONDS`. Access is checked before the lookup. A newly indexed document bumps `index_version`, so stale answers become unreachable. Never shared between clients.
- **Chats are private**: a session belongs to its author and one workspace; anyone else (including firm owners) gets 404. A terse follow-up borrows the previous question for retrieval.
- Limitation: being extractive, it cannot combine facts from several places or do arithmetic; it cites corroborating passages instead. A generative answerer could be added behind the same gate.

### Frontend
React + Vite single-page app in `frontend/` (no UI framework; the API is the only dependency).

- **Sign in / sign up** (sign-up creates a new firm you own). The session is an httpOnly cookie; no token is stored in JS.
- **Client switcher**: the sidebar lists only the workspaces the API says you may see; owners/admins can add one.
- **Documents**: drag-and-drop or pick up to 50 files; per-file result (accepted / duplicate / rejected with the reason); live status (Queued, Processing, Ready, Failed) polled every 2 s while anything is in flight; failed documents show the failed stage and error, with a Retry button.
- **Viewer**: structured fields with their page link, reconciliation checks, "needs a human look" flags (handwriting, illegible, repaired IDs), line items, and the page image with the cited box highlighted; clicking any field, row or warning jumps to its page and box. Transcript toggle and JSON download.
- **Ask**: chat with Not-found styling, "cached" tag, per-answer citations that open the viewer on the cited page and box, and a list of your earlier conversations.

Run: start the API (`uvicorn app.main:app`) and a worker (or `RUN_WORKER_IN_API=true`), then `cd frontend && npm install && npm run dev` and open http://localhost:5173 (the dev server proxies `/api` to port 8000). Demo logins are listed under Run locally. For a separate API host set `VITE_API_URL` at build time (needs CORS and a cross-site cookie; covered in the deploy step).

### Evaluation
`python eval/run_eval.py` (from `backend/`) runs 16 end-to-end checks on the synthetic documents in `fixtures/` (agreement with a buried clause, distractor notice, unanswerable questions, tenant isolation, reconciliation, OCR/handwriting, duplicates/failures, cache). Latest result: **16/16 pass**, see `eval/results.md` and `eval/README.md`. The fixtures are fictional demo documents ("FICTIONAL QA SAMPLE"); no real client data is in the repo.

## Status
Steps 0-8 done: skeleton, auth/tenancy, uploads + jobs, extraction, indexing, search/chat/cache, UI, evaluation, HLD/LLD. Remaining: deployment and the live demo link.
