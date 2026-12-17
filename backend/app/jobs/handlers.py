"""Stage handlers: fn(db, document). They must be IDEMPOTENT: delete their own earlier output for this
document, then write, so a retry after a half-finished attempt never duplicates rows.
The runner wraps each call + job completion in ONE transaction, so a crash rolls everything back.

Step 2 ships minimal real handlers (validity + plain text). Step 3 replaces extract with the
full per-page text/OCR/vision pipeline, Step 4 replaces index with clause chunking + embeddings.
"""
from pathlib import Path

import pymupdf
from sqlalchemy import delete, select
from sqlalchemy.orm import Session

from app.config import settings
from app.db.models import EXTRACT, INDEX, Document, Job, Page
from app.documents.storage import path_for
from app.jobs.errors import PermanentError, TransientError


def extract_stage(db: Session, doc: Document) -> None:
    marker = settings.simulate_transient_marker
    if marker and marker in doc.filename:
        # demo/test hook: fail on the first attempt only, with a retryable error
        job = db.scalar(select(Job).where(Job.document_id == doc.id, Job.stage == EXTRACT))
        if job and job.attempts <= 1:
            raise TransientError("simulated transient dependency failure")

    data = Path(path_for(doc.firm_id, doc.client_id, doc.sha256)).read_bytes()
    pages: list[Page] = []
    if doc.mime == "application/pdf":
        try:
            pdf = pymupdf.open(stream=data, filetype="pdf")
            n = pdf.page_count
            if n == 0:
                raise PermanentError("PDF has no pages")
            if n > settings.max_pages:
                raise PermanentError(f"PDF has {n} pages; limit is {settings.max_pages}")
            for i, page in enumerate(pdf, start=1):
                text = page.get_text("text").strip()
                pages.append(Page(document_id=doc.id, page_no=i, method="text" if text else "none", text=text))
        except PermanentError:
            raise
        except Exception as e:  # unreadable/corrupt PDF: retrying the same bytes cannot help
            raise PermanentError(f"Unreadable PDF: {e}") from e
    else:  # PNG / JPEG: one page; OCR arrives in Step 3
        pages.append(Page(document_id=doc.id, page_no=1, method="none", text=""))

    db.execute(delete(Page).where(Page.document_id == doc.id))  # idempotent rewrite
    db.add_all(pages)
    doc.pages = len(pages)


def index_stage(db: Session, doc: Document) -> None:
    """Placeholder until Step 4 (chunking + embeddings). Will delete-then-insert this document's chunks."""
    return None


HANDLERS = {EXTRACT: extract_stage, INDEX: index_stage}
