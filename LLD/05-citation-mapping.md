# 5. Citation mapping

Goal: every extracted value and every answer can be traced to **document → page → box** and opened.

## Coordinates

* Pages are **1-based**.
* A box is `[x0, y0, x1, y1]` **normalised to the page** (0..1), origin at the **top-left**, so it is independent of the
  rendering size. `pages.width/height` keep the original units the word boxes were measured in.
* Text-layer PDFs: boxes come straight from PyMuPDF word rectangles (exact). OCR pages: boxes come from Tesseract on the
  **upright, deskewed image the OCR actually read**; that same image is stored and served by the page-image endpoint
  (`GET /documents/{id}/pages/{n}/image`), so a box always lands on the right pixels even for rotated scans.

## Extraction → citation

```mermaid
flowchart LR
  W["Words with boxes<br/>(text layer or OCR)"] --> L["Rows / tables / summary rows<br/>(layout engine)"]
  L --> P["Rule-based parser<br/>roles from box labels"]
  P --> C["Cited value<br/>value · raw · Source(document_id, page, bbox, text anchor)"]
  C --> V["validate_sources()<br/>page exists · valid box · anchor text is on that page"]
```

* A `Cited` value stores the normalised `value`, the verbatim `raw`, and a `Source` with the verbatim **text anchor**.
* `validate_sources()` runs inside the pipeline and in the evaluation (`citations_verifiable`): it fails if a page does
  not exist, a box is not a valid normalised box, or the anchor text does not occur on the cited page. Expected: zero
  problems on all 14 demo documents.
* Table cells carry their own boxes; a line item's `source` is the box of its row.
* Handwritten or illegible regions become `Flag`s with page + box. A best-effort guess may be attached but is **not**
  part of the transcript and is marked `needs_review`.

## Chunk → answer citation

| Chunk field | Filled from |
|---|---|
| `page_start`, `page_end` | the lines the chunk is made of (a clause may cross a page break) |
| `bbox` | union of the chunk's lines **on its first page** (a table row: the union of its cell boxes; a summary row / party / invoice summary: the field's source box) |
| `section_path` | title › section heading › clause heading, e.g. `Vendor Service Agreement > 13. Schedule C: temperature-controlled shipments > 13.2 Operative requirement` (the "parent section") |
| `clause_ref` | the clause number, e.g. `13.2` |

A citation returned by search/chat is built from the chunk the answer sentences came from:

```json
{"document_id": "…", "filename": "agreement.pdf", "page": 13, "page_end": 13, "bbox": [x0,y0,x1,y1],
 "clause_ref": "13.2", "section_path": "… > 13.2 Operative requirement",
 "quote": "<the sentences used in the answer>", "passage": "<the whole clause = surrounding context>"}
```

* `quote` is exactly the sentence(s) shown in the answer; `passage` is the full clause for context; `section_path` is the
  parent heading chain. Only that clause (not the whole agreement) is ever returned.
* The UI turns a citation into a link: it opens the viewer on `document_id`/`page` and draws `bbox` over the page image
  (a CSS overlay in percent, so it scales). The server can also burn the box in (`?highlight=…&crop=true`) for sharing.
* Repeated running headers/footers are excluded from chunks, so a citation never points at "Page 7 of 24".

## Failure modes and how they are handled

| Situation | Behaviour |
|---|---|
| Page was OCR'd with low confidence | `low_confidence_ocr` flag, `needs_review` on affected values |
| An identifier was repaired (e.g. GSTIN `OODEMOXO105A12x%` → `05DEMOX0105A1ZX`) | repaired value kept, original in `raw`, `needs_review: true`, repair noted in the page notes |
| A clause spans two pages | `page_start` / `page_end` both reported; the box is on the first page |
| Anchor text cannot be found on its page | `validate_sources` reports it (never observed on the fixtures) |
