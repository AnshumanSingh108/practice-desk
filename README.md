# Practice Desk

Multi-tenant document intelligence for accounting practices (UBI SDE take-home).

## Layout
- `backend/` FastAPI API + worker (modules: auth, tenancy, documents, jobs, extraction, indexing, search, chat)
- `frontend/` React + Vite UI
- `eval/` repeatable evaluation checks
- `scripts/` seed and utility scripts
- `HLD/`, `LLD/` design documents

## Run locally (Neon Postgres, no Docker needed)
```
cp .env.example .env             # put your Neon DATABASE_URL in .env
cd backend
python -m venv .venv && .venv/Scripts/pip install -r requirements.txt   # Windows
alembic upgrade head             # create tables
python ../scripts/seed_demo.py   # demo firms/users/clients
uvicorn app.main:app --reload    # API on :8000, docs at /docs
cd ../frontend && npm install && npm run dev
```
Docker alternative: `docker compose up --build`.
Demo accounts (synthetic): see `backend/app/seed.py`; all share one demo password.

## Tests
```
cd backend && pip install -r requirements.txt && pytest
```

## Uploads and background jobs (Step 2)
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
- Extract/index handlers are minimal for now (page count + text-layer text; no OCR, no chunking). Steps 3 and 4 replace them.
- Demo hook: `SIMULATE_TRANSIENT_MARKER=flaky` makes files whose name contains `flaky` fail once transiently, then recover on retry.

## Status
Steps 0-2 done (skeleton; auth, tenancy, access guard, seed; uploads, dedupe, job queue, retries).
