from fastapi import APIRouter, FastAPI

from app.auth.router import router as auth_router
from app.tenancy.router import router as tenancy_router

app = FastAPI(title="Practice Desk API", version="0.1.0")

api = APIRouter(prefix="/api")
api.include_router(auth_router)
api.include_router(tenancy_router)
app.include_router(api)


@app.get("/health")
def health() -> dict:
    return {"status": "ok"}
