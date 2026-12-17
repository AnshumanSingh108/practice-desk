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
    monkeypatch.setattr(settings, "embedding_backend", "hash")  # no model download in tests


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
        doc.new_page().insert_text((72, 72), f"{text} page {i + 1} lorem ipsum dolor sit amet consectetur adipiscing elit")
    return doc.tobytes()


def upload(client, client_id, *files):
    """files: (filename, bytes) pairs"""
    return client.post(f"/api/clients/{client_id}/documents",
                       files=[("files", (n, b, "application/octet-stream")) for n, b in files])


import os  # noqa: E402
from pathlib import Path  # noqa: E402

# synthetic demo documents committed under <repo>/fixtures (override with FIXTURES_DIR)
FIXTURES = Path(os.environ.get("FIXTURES_DIR", Path(__file__).resolve().parents[2] / "fixtures"))


def fixture_bytes(rel: str) -> bytes:
    p = FIXTURES / rel
    if not p.exists():
        pytest.skip(f"fixture not found: {p} (set FIXTURES_DIR)")
    return p.read_bytes()


def need_ocr():
    from app.extraction import ocr
    from app.jobs.errors import TransientError
    try:
        ocr.ensure_available()
    except TransientError:
        pytest.skip("Tesseract is not installed")


def make_invoice_pdf(columns, rows, summary, vendor="Acme Traders", number="AT-77", dpi=None) -> bytes:
    """A synthetic invoice whose COLUMN ORDER differs from the demo files (Item | Rate | Qty | Total)."""
    doc = pymupdf.open()
    page = doc.new_page()
    page.insert_text((50, 60), f"INVOICE {number}", fontsize=18)
    page.insert_text((50, 82), "Date: 05 Nov 2026 | Currency: INR", fontsize=10)
    page.insert_text((50, 130), "SELLER", fontsize=9)
    page.insert_text((50, 144), vendor, fontsize=10)
    page.insert_text((50, 158), "GSTIN: 27AAPFU0939F1ZV", fontsize=10)
    page.insert_text((320, 130), "BILL TO", fontsize=9)
    page.insert_text((320, 144), "Blue Harbour Cafe", fontsize=10)
    xs = [50, 260, 340, 430]
    for x, h in zip(xs, columns):
        page.insert_text((x, 220), h, fontsize=10)
    y = 244
    for r in rows:
        for x, v in zip(xs, r):
            if v:
                page.insert_text((x, y), v, fontsize=10)
        y += 22
    y += 20
    for label, amt in summary:
        page.insert_text((300, y), label, fontsize=10)
        page.insert_text((430, y), amt, fontsize=10)
        y += 20
    return doc.tobytes()
