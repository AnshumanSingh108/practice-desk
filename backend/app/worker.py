"""Worker entry point: python -m app.worker  (scale by running more copies)."""
import logging

from app.db.base import SessionLocal
from app.jobs.runner import loop

if __name__ == "__main__":
    logging.basicConfig(level=logging.INFO)
    print("worker started")
    loop(SessionLocal)
