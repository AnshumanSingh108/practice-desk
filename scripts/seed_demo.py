"""Seed demo firms/users/clients. Run after migrations:
    cd backend && alembic upgrade head && python ../scripts/seed_demo.py
"""
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "backend"))

from app.db.base import SessionLocal  # noqa: E402
from app.seed import DEMO_PASSWORD, seed  # noqa: E402

if __name__ == "__main__":
    with SessionLocal() as db:
        ids = seed(db)
    print("Seeded. Demo password for all users:", DEMO_PASSWORD)
    for email in ids["users"]:
        print(" ", email)
