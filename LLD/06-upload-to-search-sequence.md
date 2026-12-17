# 6. Upload → search sequence

```mermaid
sequenceDiagram
  autonumber
  actor U as Accountant (browser)
  participant API as API (FastAPI)
  participant G as Access guard
  participant FS as File storage
  participant DB as PostgreSQL
  participant W as Worker
  participant OCR as Tesseract
  participant EMB as Embedding model

  Note over U,DB: Upload — acknowledged without waiting for processing
  U->>API: POST /clients/{c}/documents (files)
  API->>G: require_client_access(user, c)
  G-->>API: ok (else 404)
  API->>API: sniff type from bytes · size/limits · sha256
  API->>DB: SELECT document WHERE client_id=c AND sha256=…
  alt same bytes already in this workspace
    API-->>U: 202 {document_id: existing, duplicate: true}
  else new bytes
    API->>FS: save firm/c/sha256
    API->>DB: INSERT document(status=queued) + job(extract)  [one commit]
    API-->>U: 202 {document_id, status: queued}
  end

  Note over W,DB: Processing — background, fair across firms
  loop poll
    W->>DB: claim_next (SKIP LOCKED, firm cap, least-busy firm first)
  end
  W->>DB: document.status = processing, attempts+1
  W->>FS: read bytes
  alt page has a text layer
    W->>W: words + exact boxes from the PDF
  else scanned / photo
    W->>OCR: render 300 dpi → upright → deskew → OCR (2 passes + handwriting regions)
    OCR-->>W: words + boxes + confidence
  end
  W->>W: layout → tables → invoice fields → reconciliation → citations (validate_sources)
  W->>DB: delete+insert pages, extraction · job extract=succeeded · enqueue index · status=queued  [one commit]
  Note right of W: failure here ⇒ retry with backoff, then failed(extract)

  W->>DB: claim index job
  W->>W: clause-aware chunks (section path, page range, bbox)
  W->>EMB: embed chunks
  W->>DB: delete+insert chunks · client.index_version+1 · job index=succeeded · status=ready  [one commit]
  Note right of W: failure here means retry then failed(index), extraction is kept, Retry re-runs index only

  U->>API: GET /clients/{c}/documents (polls every 2 s)
  API-->>U: status queued → processing → ready

  Note over U,DB: Search — only Ready documents of this workspace
  U->>API: POST /clients/{c}/chat {question, document_id?}
  API->>G: require_client_access (+ document belongs to c)
  API->>DB: answer_cache[key(firm, client, index_version, model, scope, question)]
  alt cache hit
    DB-->>API: stored answer
  else miss
    API->>EMB: embed question
    API->>DB: vector top-K (HNSW) + full-text top-K  WHERE client_id=c AND document.status='ready'
    API->>API: rank-fuse · answer gate · pick sentences · build citations · conflict note
    API->>DB: store in cache · append to private chat session
  end
  API-->>U: {found, answer, citations[doc, page, bbox, clause, quote, passage], note?}
  U->>API: GET /documents/{id}/pages/{n}/image  (click a citation)
  API->>G: load_document → client access
  API-->>U: page image, the browser draws the cited box
```

## Observations that matter

* The upload part returns in milliseconds regardless of document size: the 202 does not wait for extraction.
* While a new document is `queued/processing`, the **older documents stay searchable** (the query filters on
  `status='ready'`, nothing is locked), and the new document becomes searchable at the single commit that sets `ready`.
* `index_version` moves at that same commit, so the cache entries created before it are never read again; there is no
  window in which a stale "Not found" survives a newly searchable document.
* Another firm's processing jobs only compete for worker slots (capped and fairly ordered); they never touch this
  workspace's rows, and its queries read only its own chunks.
