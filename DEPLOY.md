# Deploying the demo (Hugging Face Space, Docker)

One container runs everything: the API, the background worker (in-process) and the built UI, on port 7860. State lives
in Neon Postgres (data, job queue, vectors, and a durable copy of uploaded files), so the container can be restarted or
rebuilt without losing anything.

## Why this host
Free, public, no card, and the free CPU Space has 16 GB RAM / 2 vCPU, which Tesseract OCR and the embedding model
need (512 MB hosts run out of memory on a scanned page). Trade-off: a free Space sleeps after ~48 h idle and wakes on the
next request (about a minute).

## Steps
```
# one-time, interactive: create a token with WRITE access at https://huggingface.co/settings/tokens
cd backend
./.venv/Scripts/hf auth login
./.venv/Scripts/python ../scripts/deploy_space.py --dry-run                    # what will be uploaded
./.venv/Scripts/python ../scripts/deploy_space.py YOUR_USER/practice-desk --secrets
```
`--secrets` sets `DATABASE_URL` (from `backend/.env`) and a newly generated `SECRET_KEY` as Space secrets, and
`SEED_DEMO=true` so the synthetic demo firms/users exist. Values are never printed. The first build takes several
minutes (apt packages, Python wheels, and the embedding model are baked into the image).

App URL: `https://YOUR_USER-practice-desk.hf.space` (open the direct URL, not the embedded Hugging Face view, so the
session cookie is first-party).

## Configuration used in the container (see `Dockerfile`)
| Variable | Value | Why |
|---|---|---|
| `DATABASE_URL`, `SECRET_KEY` | Space **secrets** | never in the repo |
| `RUN_WORKER_IN_API` | `true` | one free container runs API + worker |
| `BLOB_MIRROR` | `true` | uploads are also stored in Postgres; the disk is a cache that is restored on demand |
| `COOKIE_SECURE` | `true` | HTTPS |
| `EMBEDDING_BACKEND` | `fastembed` | real model, baked into the image |
| `SEED_DEMO` | `true` | creates the synthetic demo accounts (shared demo password, see README) |

## Operating notes
* Migrations run on every start (`alembic upgrade head`).
* Files in Postgres: fine for a demo (a few MB); production uses object storage (see HLD).
* To reset demo data, delete documents through SQL on Neon; the seed is idempotent and only creates missing users/clients.
* Scaling out: run `python -m app.worker` as separate processes and set `RUN_WORKER_IN_API=false` on the API.
