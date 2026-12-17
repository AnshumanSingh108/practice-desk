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
