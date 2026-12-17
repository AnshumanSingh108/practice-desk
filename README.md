# Practice Desk

Multi-tenant document intelligence for accounting practices (UBI SDE take-home).

## Layout
- `backend/` FastAPI API + worker (modules: auth, tenancy, documents, jobs, extraction, indexing, search, chat)
- `frontend/` React + Vite UI
- `eval/` repeatable evaluation checks
- `scripts/` seed and utility scripts
- `HLD/`, `LLD/` design documents

## Run locally
```
cp .env.example .env
docker compose up --build        # db + api + worker
cd frontend && npm install && npm run dev
```
API health: http://localhost:8000/health

## Tests
```
cd backend && pip install -r requirements.txt && pytest
```

## Status
Step 0 (skeleton) done. See plan for Steps 1-9.
