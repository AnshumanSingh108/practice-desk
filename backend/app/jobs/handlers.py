"""Stage handlers: fn(db, document). They must be IDEMPOTENT: delete their own earlier output for this
document, then write, so a retry after a half-finished attempt never duplicates rows.
The runner wraps each call + job completion in ONE transaction, so a crash rolls everything back.

extract = the Step 3 pipeline (app/extraction). index = Step 4 (clause-aware chunks + embeddings).
"""
from pathlib import Path

from sqlalchemy import delete, select, update
from sqlalchemy.orm import Session

from app.config import settings
from app.db.models import EXTRACT, INDEX, Chunk, Client, Document, Extraction, Job, Page
from app.documents import storage
from app.documents.storage import local_path
from app.extraction import pipeline
from app.extraction.schema import ExtractionResult
from app.indexing import chunker, embedder
from app.jobs.errors import PermanentError, TransientError


def extract_stage(db: Session, doc: Document) -> None:
    marker = settings.simulate_transient_marker
    if marker and marker in doc.filename:
        # demo/test hook: fail on the first attempt only, with a retryable error
        job = db.scalar(select(Job).where(Job.document_id == doc.id, Job.stage == EXTRACT))
        if job and job.attempts <= 1:
            raise TransientError("simulated transient dependency failure")

    data = Path(local_path(doc.firm_id, doc.client_id, doc.sha256)).read_bytes()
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
    """Chunk the stored extraction, embed, and replace this document's chunks. The document only turns READY
    when the runner commits this together with the job, so 'ready' always means 'searchable'."""
    row = db.get(Extraction, doc.id)
    if row is None:
        raise PermanentError("no extraction to index")
    drafts = chunker.chunk(ExtractionResult.model_validate(row.data))
    vectors = embedder.embed_documents([d.embed_text for d in drafts])
    db.execute(delete(Chunk).where(Chunk.document_id == doc.id))  # idempotent rewrite
    model = embedder.model_id()
    for i, (d, v) in enumerate(zip(drafts, vectors)):
        db.add(Chunk(document_id=doc.id, firm_id=doc.firm_id, client_id=doc.client_id, ordinal=i, kind=d.kind,
                     section_path=d.section_path, clause_ref=d.clause_ref, page_start=d.page_start,
                     page_end=d.page_end, bbox=list(d.bbox) if d.bbox else None, text=d.text,
                     embedding=v, embed_model=model))
    db.execute(update(Client).where(Client.id == doc.client_id).values(index_version=Client.index_version + 1))


HANDLERS = {EXTRACT: extract_stage, INDEX: index_stage}
