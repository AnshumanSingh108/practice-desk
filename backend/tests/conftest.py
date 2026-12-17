import pytest
from fastapi.testclient import TestClient
from sqlalchemy import create_engine
from sqlalchemy.orm import sessionmaker
from sqlalchemy.pool import StaticPool

from app.auth import security
from app.db import models  # noqa: F401  (register tables)
from app.db.base import Base, get_db
from app.main import app
from app.seed import DEMO_PASSWORD, seed

security.BCRYPT_ROUNDS = 4  # fast hashing in tests


@pytest.fixture()
def Session():
    engine = create_engine(
        "sqlite://", connect_args={"check_same_thread": False}, poolclass=StaticPool
    )
    Base.metadata.create_all(engine)
    return sessionmaker(bind=engine, expire_on_commit=False)


@pytest.fixture()
def ids(Session):
    with Session() as db:
        return seed(db)


@pytest.fixture()
def make_client(Session, ids):
    """Each call = a separate browser session (own cookie jar)."""
    def override():
        with Session() as db:
            yield db

    app.dependency_overrides[get_db] = override

    def make(email: str | None = None) -> TestClient:
        c = TestClient(app)
        if email:
            r = c.post("/api/auth/login", json={"email": email, "password": DEMO_PASSWORD})
            assert r.status_code == 200, r.text
        return c

    yield make
    app.dependency_overrides.clear()


import pymupdf  # noqa: E402

from app.config import settings  # noqa: E402
from app.jobs.runner import run_one  # noqa: E402


@pytest.fixture(autouse=True)
def isolated_settings(monkeypatch, tmp_path):
    monkeypatch.setattr(settings, "storage_dir", str(tmp_path / "storage"))
    monkeypatch.setattr(settings, "job_backoff_seconds", 0.0)  # retries run immediately in tests
    monkeypatch.setattr(settings, "simulate_transient_marker", "")


@pytest.fixture()
def drain(Session):
    """Run the worker until no job is runnable. Returns how many jobs ran."""
    def go(handlers=None, limit=100):
        n = 0
        while n < limit and run_one(Session, "test-worker", handlers):
            n += 1
        return n
    return go


def make_pdf(text: str, pages: int = 1) -> bytes:
    doc = pymupdf.open()
    for i in range(pages):
        doc.new_page().insert_text((72, 72), f"{text} page {i + 1}")
    return doc.tobytes()


def upload(client, client_id, *files):
    """files: (filename, bytes) pairs"""
    return client.post(f"/api/clients/{client_id}/documents",
                       files=[("files", (n, b, "application/octet-stream")) for n, b in files])
