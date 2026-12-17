"""Stage handlers: fn(db, document). They must be IDEMPOTENT: delete their own earlier output for this
document, then write, so a retry after a half-finished attempt never duplicates rows.
The runner wraps each call + job completion in ONE transaction, so a crash rolls everything back.

extract = the Step 3 pipeline (app/extraction). index is still a placeholder until Step 4 (clause chunking + embeddings).
"""
from pathlib import Path

from sqlalchemy import delete, select
from sqlalchemy.orm import Session

from app.config import settings
from app.db.models import EXTRACT, INDEX, Document, Extraction, Job, Page
from app.documents import storage
from app.documents.storage import path_for
from app.extraction import pipeline
from app.jobs.errors import TransientError


def extract_stage(db: Session, doc: Document) -> None:
    marker = settings.simulate_transient_marker
    if marker and marker in doc.filename:
        # demo/test hook: fail on the first attempt only, with a retryable error
        job = db.scalar(select(Job).where(Job.document_id == doc.id, Job.stage == EXTRACT))
        if job and job.attempts <= 1:
            raise TransientError("simulated transient dependency failure")

    data = Path(path_for(doc.firm_id, doc.client_id, doc.sha256)).read_bytes()
    result, images = pipeline.extract(data, doc.mime, doc.id)  # PermanentError / TransientError carry the retry policy

    db.execute(delete(Page).where(Page.document_id == doc.id))  # idempotent rewrite
    db.execute(delete(Extraction).where(Extraction.document_id == doc.id))
    for p in result.pages:
        db.add(Page(document_id=doc.id, page_no=p.page_no, method=p.method, text=p.text,
                    width=p.width, height=p.height, words=p.words))
    payload = result.model_dump(mode="json")
    for p in payload["pages"]:
        p["words"] = None  # words live on the pages table; the export adds them back on request
    db.add(Extraction(document_id=doc.id, schema_version=result.schema_version, data=payload))
    doc.pages = result.page_count
    for n, img in images.items():  # content-addressed files: rewriting on retry is harmless
        storage.save_page_image(doc.firm_id, doc.client_id, doc.sha256, n, img)


def index_stage(db: Session, doc: Document) -> None:
    """Placeholder until Step 4 (chunking + embeddings). Will delete-then-insert this document's chunks."""
    return None


HANDLERS = {EXTRACT: extract_stage, INDEX: index_stage}
