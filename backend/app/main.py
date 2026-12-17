import threading
from contextlib import asynccontextmanager

from fastapi import APIRouter, FastAPI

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
