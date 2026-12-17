# 1. Architecture

## System diagram

Every box inside a **client workspace** only ever holds that client's data. A **firm** contains workspaces; a user
reaches a workspace only if the access module says so (owners/admins: all clients of their firm; accountants and client
users: assigned clients only; anything else answers 404).

```mermaid
flowchart TB
  subgraph Browser
    UI["React SPA<br/>login · clients · upload · status · viewer · chat"]
  end

  subgraph API["API (FastAPI) — stateless, horizontally scalable"]
    AUTH["Auth<br/>httpOnly JWT cookie"]
    GUARD["Access guard<br/>firm membership + client assignment"]
    UP["Upload endpoint<br/>validate · sha256 · dedupe · enqueue"]
    VIEW["Extraction / page-image endpoints"]
    CHAT["Search + chat endpoint<br/>cache lookup · retrieve · answer gate"]
  end

  subgraph Worker["Worker (same image, own process) — scaled on queue depth"]
    CLAIM["Claim job<br/>SKIP LOCKED · per-firm cap · least-busy firm first"]
    EXT["extract stage<br/>PDF text layer or OCR → blocks, tables,<br/>invoice fields, reconciliation, citations"]
    IDX["index stage<br/>clause-aware chunks → embeddings"]
  end

  subgraph PG["PostgreSQL (Neon) — one database"]
    subgraph FIRM["Firm A rows (firm_id on every row)"]
      subgraph WS1["Client workspace: Juniper"]
        D1[("documents · pages ·<br/>extractions")]
        C1[("chunks: text + vector + tsvector")]
      end
      subgraph WS2["Client workspace: Meridian"]
        D2[("documents · pages ·<br/>extractions")]
        C2[("chunks: text + vector + tsvector")]
      end
    end
    FIRMB["Firm B rows (same tables, other firm_id)"]
    JOBS[("jobs queue")]
    CACHE[("answer_cache<br/>key = firm|client|index_version|model|scope|question")]
    CHATDB[("chat sessions/messages<br/>private to author")]
  end

  FILES[("File storage<br/>content-addressed<br/>firm/client/sha256")]
  OCR["Tesseract OCR (local CPU)"]
  EMB["Embedding model bge-small (local ONNX)"]

  UI -->|HTTPS + cookie| AUTH --> GUARD
  GUARD --> UP & VIEW & CHAT
  UP -->|bytes| FILES
  UP -->|document + job rows| D1 & JOBS
  CLAIM --> JOBS
  CLAIM --> EXT --> IDX
  EXT -->|read bytes| FILES
  EXT -.-> OCR
  EXT -->|pages, extraction| D1
  IDX -.-> EMB
  IDX -->|chunks · bump index_version · status=ready| C1
  VIEW --> D1 & FILES
  CHAT --> CACHE
  CHAT -->|"WHERE client_id = ? AND status = 'ready'"| C1
  CHAT --> CHATDB
```

## Components

| Component | Responsibility | Notes |
|---|---|---|
| React SPA | Upload, live status, extraction viewer with highlighted citations, chat | No secrets in the browser; session is an httpOnly cookie |
| API | Auth, access checks, upload acknowledgement, read APIs, search/chat | Stateless; also can host the worker loop in-process for tiny deployments (`RUN_WORKER_IN_API`) |
| Worker | Runs `extract` then `index` jobs | Same code image; `python -m app.worker`. Scale by count |
| PostgreSQL | System of record **and** job queue, vector index (pgvector HNSW), full-text index (GIN) | One transactional store keeps "ready ⇔ searchable" simple |
| File storage | Original bytes + rendered page images for OCR pages | Content-addressed; local disk in the prototype, object storage in production |
| Tesseract | OCR for scanned/photo pages | Local CPU; slow dependency isolated in the worker |
| Embedding model | 384-d sentence embeddings | Local ONNX, no API key; model name stored on every chunk |

## Request flows

**Upload.** Browser → API: type is sniffed from bytes (not the filename), size/page limits checked, SHA-256 computed.
Same bytes already in this workspace → the existing document id is returned (no second row, no second job). Otherwise
bytes are stored, a `documents` row (status *Queued*) and an `extract` job are written, and the API answers `202` with
the document id immediately.

**Processing.** A worker claims the next job (fair across firms), runs the stage in one transaction together with
marking the job done, and enqueues the next stage. `extract` writes pages/blocks/tables/structured fields and the
citation boxes; `index` chunks the stored extraction, embeds, replaces the document's chunks, bumps the workspace's
`index_version`, and only then is the document *Ready*. A failure records the stage (`extract` or `index`) and error.

**Chat.** Browser → API: access check for the workspace (and the document, if the question is scoped to one), then
cache lookup (key includes firm, client, `index_version`, model, scope, normalised question). On a miss: hybrid
retrieval (vector + full-text, fused by rank) restricted to this workspace's *Ready* documents, an answer gate, and
extractive answer assembly with citations. The result is cached and stored in the user's private chat history.

**Evidence.** A citation carries document id, 1-based page and a normalised box. The viewer opens the page image and
draws the box; the extraction JSON can be downloaded.

## Tenancy and trust boundaries

* **Firm boundary:** `firm_id` is on every data row; users belong to firms through `firm_members` with a role.
* **Client boundary:** accountants and client users reach only clients they are assigned to. `client_id` is on
  documents, chunks, jobs, chats and cache entries; retrieval SQL always filters `client_id` **and** joins
  `documents.status = 'ready'` for that same client.
* **Why 404 and not 403:** an unassigned member and a member of another firm get the same response as a missing id, so
  ids reveal nothing.
* **Uploaded content is data.** It is never interpreted as instructions; there is no generative model reading it, so
  there is no prompt-injection surface. OCR/PDF parsing runs in the worker, not the API.
* **Secrets** (database URL, signing key) live in environment variables on the server; `.env*` is git-ignored.

## Prototype deployment vs production

| | Prototype | Production shape |
|---|---|---|
| API | one container | N stateless replicas behind a load balancer |
| Worker | in-process thread or one process | pool scaled on queue depth, OCR pool separated from light jobs |
| Database | Neon free tier | managed Postgres + read replica for search |
| Files | server disk | object storage (S3-compatible) |
| Embeddings / OCR | local CPU | same, on dedicated worker nodes; optional vision model for handwriting |
