import logging
import os
import socket
import threading
import time

from sqlalchemy.orm import sessionmaker

from app.config import settings
from app.db.models import Document, Job
from app.jobs import queue
from app.jobs.errors import PermanentError
from app.jobs.handlers import HANDLERS

log = logging.getLogger("worker")


def run_one(session_factory: sessionmaker, worker_id: str, handlers=None) -> bool:
    """Claim and run at most one job. Returns False when nothing was runnable.
    A failing job never raises out of here, so it cannot block other jobs."""
    handlers = handlers or HANDLERS
    with session_factory() as db:
        job = queue.claim_next(db, worker_id)
        if job is None:
            return False
        job_id, doc_id, stage = job.id, job.document_id, job.stage
    with session_factory() as db:
        try:
            job, doc = db.get(Job, job_id), db.get(Document, doc_id)
            handlers[stage](db, doc)
            queue.complete(db, job)
            db.commit()  # handler output + job completion are one atomic write
        except Exception as exc:
            db.rollback()
            permanent = isinstance(exc, PermanentError)
            queue.record_failure(db, job_id, exc, permanent)
            log.warning("job %s (%s) failed%s: %s", job_id, stage, " permanently" if permanent else "", exc)
    return True


def loop(session_factory: sessionmaker, stop: threading.Event | None = None) -> None:
    worker_id = f"{socket.gethostname()}-{os.getpid()}"
    stop = stop or threading.Event()
    last_sweep = 0.0
    while not stop.is_set():
        if time.monotonic() - last_sweep > 60:
            with session_factory() as db:
                n = queue.recover_stale(db)
            if n:
                log.warning("requeued %d stale job(s)", n)
            last_sweep = time.monotonic()
        try:
            did_work = run_one(session_factory, worker_id)
        except Exception:  # e.g. database briefly unreachable; never kill the loop
            log.exception("worker iteration failed")
            did_work = False
        if not did_work:
            stop.wait(settings.worker_poll_seconds)
