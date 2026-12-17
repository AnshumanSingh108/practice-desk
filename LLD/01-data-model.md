# 1. Data model

PostgreSQL, SQLAlchemy models in `backend/app/db/models.py`, migrations `backend/alembic/versions/0001…0005`.
IDs are UUID strings. Every row that belongs to customer data carries `firm_id`, and everything below a workspace also
carries `client_id`.

```mermaid
erDiagram
  FIRMS ||--o{ FIRM_MEMBERS : has
  USERS ||--o{ FIRM_MEMBERS : "belongs to"
  FIRMS ||--o{ CLIENTS : owns
  CLIENTS ||--o{ CLIENT_ASSIGNMENTS : "visible to"
  USERS ||--o{ CLIENT_ASSIGNMENTS : "assigned"
  CLIENTS ||--o{ DOCUMENTS : holds
  DOCUMENTS ||--o{ JOBS : "one per stage"
  DOCUMENTS ||--o{ PAGES : "per page"
  DOCUMENTS ||--|| EXTRACTIONS : "full result"
  DOCUMENTS ||--o{ CHUNKS : indexed_as
  CLIENTS ||--o{ CHAT_SESSIONS : scopes
  USERS ||--o{ CHAT_SESSIONS : authors
  CHAT_SESSIONS ||--o{ CHAT_MESSAGES : contains
  CLIENTS ||--o{ ANSWER_CACHE : scopes

  FIRMS { string id PK
          string name }
  USERS { string id PK
          string email UK
          string password_hash }
  FIRM_MEMBERS { string firm_id PK
                 string user_id PK
                 string role "owner|admin|accountant|client_user" }
  CLIENTS { string id PK
            string firm_id FK
            string name "unique per firm"
            int index_version "bumped when a document becomes searchable" }
  CLIENT_ASSIGNMENTS { string client_id PK
                       string user_id PK }
  DOCUMENTS { string id PK
              string firm_id
              string client_id
              string filename
              string sha256 "unique with client_id"
              string mime
              int size
              int pages
              string status "queued|processing|ready|failed"
              string failed_stage "extract|index"
              text error }
  JOBS { string id PK
         string document_id "unique with stage"
         string firm_id "for fairness"
         string stage "extract|index"
         string state "queued|running|succeeded|failed"
         int attempts
         int max_attempts
         datetime next_run_at
         datetime locked_at
         text last_error }
  PAGES { string document_id PK
          int page_no PK "1-based"
          string method "text|ocr"
          text text
          float width
          float height
          json words "[text,x0,y0,x1,y1,conf,raw] normalised" }
  EXTRACTIONS { string document_id PK
                string schema_version
                json data "ExtractionResult" }
  CHUNKS { string id PK
           string document_id FK
           string firm_id
           string client_id
           int ordinal
           string kind "clause|text|table_row|summary|party|invoice_summary"
           text section_path
           string clause_ref
           int page_start
           int page_end
           json bbox
           text text
           vector embedding "384-d, pgvector"
           string embed_model
           tsvector tsv "generated, Postgres only" }
  CHAT_SESSIONS { string id PK
                  string firm_id
                  string client_id FK
                  string user_id FK }
  CHAT_MESSAGES { string id PK
                  string session_id FK
                  string role
                  text content
                  json result "found, citations, note" }
  ANSWER_CACHE { string key PK "sha256"
                 string client_id
                 int index_version
                 json response
                 int hits }
```

## Constraints that carry design decisions

| Constraint | Purpose |
|---|---|
| `users.email` unique | one account per email; sign-up always creates a **new** firm, it never joins one |
| `clients (firm_id, name)` unique | no two workspaces with the same name in a firm |
| `documents (client_id, sha256)` unique | **exact-byte deduplication inside a workspace**. Same bytes in another workspace are a different document (workspaces never share data). A new file with the same *filename* but different bytes is a new document |
| `jobs (document_id, stage)` unique | enqueueing a stage twice is a no-op; a retry reuses the same job row |
| `pages (document_id, page_no)` PK, `chunks` rewritten per document | stages are idempotent: delete-then-insert for the document, in the same transaction as job completion |
| `client_assignments (client_id, user_id)` PK | an assignment exists or it does not |

## Indexes

* `documents(firm_id)`, `documents(client_id)`, `chunks(document_id)`, `chunks(firm_id)`, `chunks(client_id)`,
  `jobs(document_id)`, `jobs(state)`, `chat_sessions(client_id|user_id|firm_id)`, `answer_cache(client_id)`.
* Postgres only (created in migration `0004` under a dialect guard so tests run on SQLite):
  `chunks.tsv` generated column `to_tsvector('english', section_path || ' ' || text)` with a **GIN** index, and an
  **HNSW** index on `chunks.embedding` with `vector_cosine_ops`.

## What lives where

| Data | Table | Written by | Rewritten on retry? |
|---|---|---|---|
| Original bytes | file storage (`firm/client/sha256`) | upload | no (content-addressed; same bytes ⇒ same path) |
| Per-page text + word boxes | `pages` | extract stage | yes (delete then insert) |
| Structured result, tables, citations, warnings, flags | `extractions.data` | extract stage | yes |
| OCR page images (for highlights) | file storage | extract stage | yes (same path) |
| Retrievable passages + vectors | `chunks` | index stage | yes |
| Workspace index version | `clients.index_version` | index stage (+1 per indexed document) | +1 again, which only invalidates caches |
| Answers | `answer_cache` | chat | overwritten |
| Conversations | `chat_sessions`, `chat_messages` | chat | no |

## Retention and deletion (not implemented)

There is no delete endpoint in the prototype. Production would add per-document and per-workspace deletion that removes
the file, pages, extraction, chunks and cache entries in one transaction, and a retention policy per firm.
