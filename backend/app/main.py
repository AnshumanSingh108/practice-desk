import logging
import os
import threading
from pathlib import Path
from contextlib import asynccontextmanager

from fastapi import APIRouter, FastAPI
from fastapi.staticfiles import StaticFiles

from app.config import settings
from app.db.base import SessionLocal
from app.documents.router import router as documents_router
from app.extraction.router import router as extraction_router
from app.jobs.runner import loop
from app.search.router import router as search_router

from app.auth.router import router as auth_router
from app.tenancy.router import router as tenancy_router

@asynccontextmanager
async def lifespan(_: FastAPI):
    """Optional: run the worker loop in-process (free-tier hosting). Production runs `python -m app.worker`."""
    if settings.seed_demo:  # deployed demo only: synthetic firms/users, idempotent
        from app.seed import seed
        with SessionLocal() as db:
            seed(db)
        logging.getLogger("app").info("demo data ensured")
    if settings.run_worker_in_api and settings.embedding_backend == "fastembed":
        # load the embedding model now so the first question after a cold start is not slow
        from app.indexing import embedder
        threading.Thread(target=lambda: embedder.embed_query("warm up"), daemon=True).start()
    stop = threading.Event()
    if settings.run_worker_in_api:
        threading.Thread(target=loop, args=(SessionLocal, stop), daemon=True).start()
    yield
    stop.set()


app = FastAPI(title="Practice Desk API", version="0.1.0", lifespan=lifespan)

api = APIRouter(prefix="/api")
api.include_router(auth_router)
api.include_router(tenancy_router)
api.include_router(documents_router)
api.include_router(extraction_router)
api.include_router(search_router)
app.include_router(api)


@app.get("/health")
def health() -> dict:
    return {"status": "ok"}


# Single-container deployment: the built React app is served by the API (same origin, so no CORS and the session
# cookie is first-party). Registered last so /api and /health always win.
_dist = Path(os.environ.get("FRONTEND_DIST", Path(__file__).resolve().parents[2] / "frontend" / "dist"))
if settings.serve_frontend and (_dist / "index.html").exists():
    app.mount("/", StaticFiles(directory=_dist, html=True), name="frontend")
