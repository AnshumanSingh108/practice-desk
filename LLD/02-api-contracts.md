# 2. API contracts

Base path `/api`. JSON in and out. Authentication is an httpOnly cookie `pd_token` (JWT, 12 h); `Authorization: Bearer <token>`
is also accepted (the login response returns the token for scripts). Interactive docs are served by FastAPI at `/docs`.

**Errors** are `{"detail": "<message>"}`; validation errors (422) have a list of messages.

| Status | Meaning |
|---|---|
| 401 | not signed in / bad credentials |
| 403 | signed in, can see the firm, but the action needs owner/admin |
| 404 | does not exist **or you may not see it** (deliberately indistinguishable) |
| 409 | conflict (duplicate name/email, retry of a non-failed document, extraction not produced yet) |
| 413 | too many files in a batch |
| 422 | invalid input; for a fully rejected upload batch the body is `{"detail": {"message", "results": [...]}}` |

## Auth

| Method | Path | Body | Success | Notes |
|---|---|---|---|---|
| POST | `/auth/signup` | `{email, password(8–72), firm_name}` | 201 `Me` + cookie | creates a **new** firm owned by the caller. 409 if the email exists |
| POST | `/auth/login` | `{email, password}` | 200 `Me` + `token` + cookie | 401 on bad credentials |
| POST | `/auth/logout` | – | 204 | clears the cookie |
| GET | `/auth/me` | – | 200 `Me` | `Me = {id, email, firms: [{firm_id, firm_name, role}]}` |

## Firms, clients, members (access: see [03-access-checks.md](03-access-checks.md))

| Method | Path | Who | Success |
|---|---|---|---|
| GET | `/firms/{firm_id}/clients` | member | 200 `[{id, firm_id, name}]` – only clients the caller may see |
| POST | `/firms/{firm_id}/clients` | owner/admin | 201 `{id, firm_id, name}`; 409 duplicate name |
| GET | `/clients/{client_id}` | assigned or admin | 200 `{id, firm_id, name}` |
| GET | `/firms/{firm_id}/members` | owner/admin | 200 `[{user_id, email, role}]` |
| POST | `/firms/{firm_id}/members` | owner/admin | 201 `{user_id, email, role}`; body `{email, role: admin|accountant|client_user, password?}` (password required for a new account); 409 already a member |
| POST | `/clients/{client_id}/assignments` | owner/admin | 201 `{client_id, user_id}`; assignee must already be in the firm (422) |
| DELETE | `/clients/{client_id}/assignments/{user_id}` | owner/admin | 204 |

## Documents

### `POST /clients/{client_id}/documents` — upload (multipart, field `files`, repeatable)
Returns **202** immediately; nothing waits for OCR or indexing.
```json
{"results": [
  {"filename": "inv.pdf", "document_id": "uuid", "status": "queued", "duplicate": false},
  {"filename": "inv-again.pdf", "document_id": "same-uuid", "status": "ready", "duplicate": true},
  {"filename": "x.exe", "document_id": null, "status": "rejected", "duplicate": false,
   "error": {"code": "unsupported_type", "message": "Only PDF, PNG and JPEG files are accepted"}}
]}
```
Rejection codes: `empty`, `too_large` (20 MB), `unsupported_type` (decided from bytes), `workspace_limit` (50 PDFs / 50 images).
Per-file problems never fail the batch; if **every** file is rejected the status is 422 with the same `results`.
Max 50 files per request (413).

### `GET /clients/{client_id}/documents` → `[Document]`, newest first
### `GET /documents/{id}` → `Document + jobs`
```json
{"id": "uuid", "client_id": "uuid", "filename": "…", "mime": "application/pdf", "size": 12345, "pages": 3,
 "status": "queued|processing|ready|failed", "failed_stage": null, "error": null,
 "created_at": "…", "updated_at": "…",
 "jobs": [{"stage": "extract", "state": "succeeded", "attempts": 1, "max_attempts": 3, "last_error": null},
          {"stage": "index",   "state": "succeeded", "attempts": 1, "max_attempts": 3, "last_error": null}]}
```
`failed_stage` is `extract` or `index`, so a reviewer can tell which half failed.

### `POST /documents/{id}/retry` → 200 `Document`
Only for `failed` documents (409 otherwise). Re-queues **only the failed stage** with a fresh attempt counter; earlier
stages' output is kept.

## Extraction and evidence

### `GET /documents/{id}/extraction[?include=words][&download=true]` → `ExtractionResult`
409 until the extract stage has produced a result. `include=words` adds every word with its box; `download=true` sends it as a file.

```text
ExtractionResult {
  schema_version, document_id, mime, page_count,
  doc_type: invoice | credit_note | gst_registration | register | document,
  pages: [PageResult], invoice?: Invoice, registration?: Party, key_values: [KeyValue],
  warnings: [Warning], flags: [Flag], pipeline: {…}
}
PageResult { page_no (1-based), method: text|ocr, width, height, text (reading order),
             blocks: [Block], flags, notes, words? }
Block      { kind: text|table|summary, bbox, lines: [{text, bbox, handwritten}],
             table?: {header: [str], rows: [[{text, bbox, confidence}]]}, summary?: [{label, amount, raw, bbox}] }
Invoice    { doc_type, vendor, invoice_number, date, currency, parties{seller|bill_to|ship_to|manufacturer: Party},
             references: [{label, value}], line_items: [LineItem], summary_lines: [SummaryLine],
             displayed_total, computed }
Cited      { value, raw, source?: Source, confidence?, needs_review, note?, suggested? }
Source     { document_id, page (1-based), bbox [x0,y0,x1,y1] normalised 0..1 from top-left, text (verbatim anchor) }
Warning    { code, severity: warning|info, message, page?, source?, details }
Flag       { kind: low_confidence_ocr|handwritten|illegible|orientation_uncertain|blank_page|invalid_format,
             page, bbox, text? (unverified guess, NOT in the transcript), confidence?, needs_review, note }
```
Rules of the contract: money/quantities are exact decimal **strings**; dates are ISO; `null` means *not present on the
page* (never `0`); `raw` is exactly what the page showed; a repaired or uncertain value has `needs_review: true`;
`suggested` is a derivable alternative that is **never applied**. Warning codes: `total_mismatch`,
`rows_vs_subtotal_mismatch`, `page_subtotal_mismatch`, `row_arithmetic_mismatch`, `missing_value`,
`gstin_format_invalid`, `field_not_found`, `ocr_unavailable`, …

### `GET /documents/{id}/pages/{n}[?include=words]` → one `PageResult` (404 if out of range)
### `GET /documents/{id}/pages/{n}/image[?width=200..2000][&highlight=x0,y0,x1,y1][&crop=true]` → `image/png`
Text-layer pages are rendered from the PDF; OCR pages return the exact upright image the OCR read, so boxes line up.
`highlight` draws the box (invalid boxes ⇒ 422); `crop=true` crops around it.

## Search and chat (workspace-scoped; only **Ready** documents are searched)

### `GET /clients/{client_id}/search?q=…[&document_id=…]` → `{query, results: [Citation + {kind, score}]}`
Ranked evidence without an answer.

### `POST /clients/{client_id}/chat`
```json
{"question": "…(2–1000 chars)", "session_id": null, "document_id": null}
```
`document_id` null ⇒ all Ready documents in the workspace; otherwise that one document (404 if it is not in this workspace).
`session_id` null ⇒ a new private session.

```json
{"session_id": "uuid", "question": "…", "cached": false, "found": true,
 "answer": "13.2 Operative requirement The parties agree that … within 14 calendar days … This specific rule overrides … (13.2)",
 "note": "Other passages state different values: p.1 (30 calendar days). The first citation is used because it states that it overrides the general rule; …",
 "citations": [{
    "document_id": "uuid", "filename": "agreement.pdf", "page": 13, "page_end": 13,
    "bbox": [0.08, 0.31, 0.92, 0.42], "clause_ref": "13.2",
    "section_path": "Vendor Service Agreement > 13. Schedule C: … > 13.2 Operative requirement",
    "quote": "the sentences the answer used", "passage": "the whole clause (surrounding context)", "similarity": 0.79}]}
```
When the documents do not support an answer: `{"found": false, "answer": "Not found in the documents uploaded for this client.", "citations": []}`.
`note` appears only when cited passages state different values.

### `GET /clients/{client_id}/chat/sessions` → the caller's own sessions
### `GET /clients/{client_id}/chat/sessions/{session_id}` → `{id, title, messages: [{role, content, result, created_at}]}`
A session belongs to its author and one workspace; anyone else (including firm owners) gets 404.

## Health
`GET /health` → `{"status": "ok"}` (no auth, no data).
