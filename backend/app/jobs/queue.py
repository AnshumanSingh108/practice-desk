"""Postgres-backed job queue.

Job states:   queued -> running -> succeeded | failed ; running -> queued (retry / stale recovery)
Document status mirrors the document's *current* job:
    job queued -> "queued", job running -> "processing", index succeeded -> "ready", job failed -> "failed"
A document only becomes "ready" after the index stage commits, so search never sees a half-built index.

Claiming uses SELECT ... FOR UPDATE SKIP LOCKED (ignored on SQLite, which tests use single-threaded),
so several workers can pull jobs without blocking each other or taking the same job.
"""
from datetime import timedelta

from sqlalchemy import func, select
from sqlalchemy.orm import Session

from app.config import settings
from app.db.models import (
    EXTRACT, FAILED, INDEX, J_FAILED, J_QUEUED, J_RUNNING, J_SUCCEEDED, PROCESSING,
    QUEUED, READY, Document, Job, now,
)

NEXT_STAGE = {EXTRACT: INDEX, INDEX: None}


def enqueue(db: Session, doc: Document, stage: str) -> Job:
    """Idempotent: a second call for the same (document, stage) returns the existing job."""
    job = db.scalar(select(Job).where(Job.document_id == doc.id, Job.stage == stage))
    if job is None:
        job = Job(document_id=doc.id, firm_id=doc.firm_id, stage=stage,
                  max_attempts=settings.job_max_attempts, next_run_at=now())
        db.add(job)
    return job


def claim_next(db: Session, worker_id: str) -> Job | None:
    """Pick the next runnable job. Firms already running the most jobs go last, and a firm at
    per_firm_max_running_jobs is skipped, so one busy firm cannot starve the others.
    The cap is soft under concurrent workers (counts can be momentarily stale)."""
    running = (
        select(Job.firm_id.label("firm_id"), func.count().label("n"))
        .where(Job.state == J_RUNNING).group_by(Job.firm_id).subquery()
    )
    busy = func.coalesce(running.c.n, 0)
    job = db.scalar(
        select(Job)
        .outerjoin(running, running.c.firm_id == Job.firm_id)
        .where(Job.state == J_QUEUED, Job.next_run_at <= now(), busy < settings.per_firm_max_running_jobs)
        .order_by(busy, Job.next_run_at)
        .limit(1)
        .with_for_update(skip_locked=True, of=Job)
    )
    if job is None:
        return None
    job.state, job.locked_by, job.locked_at = J_RUNNING, worker_id, now()
    job.attempts += 1
    db.get(Document, job.document_id).status = PROCESSING
    db.commit()
    return job


def complete(db: Session, job: Job) -> None:
    """Mark a job done and queue the next stage (or mark the document ready). Caller commits."""
    job.state, job.locked_by, job.locked_at, job.last_error = J_SUCCEEDED, None, None, None
    doc = db.get(Document, job.document_id)
    nxt = NEXT_STAGE[job.stage]
    if nxt:
        enqueue(db, doc, nxt)
        doc.status = QUEUED
    else:
        doc.status, doc.failed_stage, doc.error = READY, None, None


def record_failure(db: Session, job_id: str, exc: Exception, permanent: bool) -> Job:
    """Retry with exponential backoff until max_attempts; permanent errors fail immediately."""
    job = db.get(Job, job_id)
    doc = db.get(Document, job.document_id)
    msg = f"{type(exc).__name__}: {exc}"[:2000]
    job.last_error, job.locked_by, job.locked_at = msg, None, None
    if permanent or job.attempts >= job.max_attempts:
        job.state = J_FAILED
        doc.status, doc.failed_stage, doc.error = FAILED, job.stage, msg
    else:
        job.state = J_QUEUED
        job.next_run_at = now() + timedelta(seconds=settings.job_backoff_seconds * 2 ** (job.attempts - 1))
        doc.status = QUEUED
    db.commit()
    return job


def recover_stale(db: Session, older_than_seconds: int | None = None) -> int:
    """Jobs 'running' for too long belong to a crashed worker: requeue them (or fail if out of attempts)."""
    secs = settings.job_stale_seconds if older_than_seconds is None else older_than_seconds
    stale = list(db.scalars(
        select(Job).where(Job.state == J_RUNNING, Job.locked_at < now() - timedelta(seconds=secs))
    ))
    for job in stale:
        doc = db.get(Document, job.document_id)
        job.locked_by = job.locked_at = None
        if job.attempts >= job.max_attempts:
            job.state, job.last_error = J_FAILED, "worker lost; out of attempts"
            doc.status, doc.failed_stage, doc.error = FAILED, job.stage, job.last_error
        else:
            job.state, job.next_run_at, job.last_error = J_QUEUED, now(), "worker lost; requeued"
            doc.status = QUEUED
    db.commit()
    return len(stale)


def retry_failed(db: Session, doc: Document) -> bool:
    """Manual retry of the failed stage only (earlier stages' output is kept). False if not failed."""
    if doc.status != FAILED:
        return False
    job = db.scalar(select(Job).where(Job.document_id == doc.id, Job.stage == doc.failed_stage))
    if job is None or job.state != J_FAILED:
        return False
    job.state, job.attempts, job.next_run_at = J_QUEUED, 0, now()
    doc.status, doc.failed_stage, doc.error = QUEUED, None, None
    db.commit()
    return True
