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

## Status
Step 0 skeleton and Step 1 (auth, tenancy, access guard, seed) done.
