import hashlib
import os

from fastapi import APIRouter, Depends, File, HTTPException, UploadFile
from sqlalchemy import func, select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

from app.auth.deps import get_current_user
from app.config import settings
from app.db.base import get_db
from app.db.models import Document, Job, User
from app.documents import storage
from app.documents.validate import PDF, Rejection, validate
from app.jobs import queue
from app.tenancy import guard

router = APIRouter(tags=["documents"])


def _doc(d: Document) -> dict:
    return {
        "id": d.id, "client_id": d.client_id, "filename": d.filename, "mime": d.mime,
        "size": d.size, "pages": d.pages, "status": d.status,
        "failed_stage": d.failed_stage, "error": d.error,
        "created_at": d.created_at, "updated_at": d.updated_at,
    }


def _load(db: Session, user: User, document_id: str) -> Document:
    """Every document route goes through here: the document's client must be accessible to the caller."""
    doc = db.get(Document, document_id)
    if doc is None:
        raise guard.not_found()
    guard.require_client_access(db, user, doc.client_id)
    return doc


@router.post("/clients/{client_id}/documents", status_code=202)
def upload(client_id: str, files: list[UploadFile] = File(...),
           user: User = Depends(get_current_user), db: Session = Depends(get_db)):
    """Accepts a batch. Returns immediately with a document id per file; processing happens in the worker.
    Per-file problems are reported per file and never fail the rest of the batch."""
    client = guard.require_client_access(db, user, client_id)
    if len(files) > settings.max_files_per_batch:
        raise HTTPException(413, f"At most {settings.max_files_per_batch} files per batch")
    results = []
    for f in files:
        name = os.path.basename((f.filename or "file").replace("\\", "/"))[:255] or "file"
        data = f.file.read(settings.max_file_bytes + 1)
        mime, rejection = validate(data)
        if rejection is None:
            sha = hashlib.sha256(data).hexdigest()
            existing = db.scalar(select(Document).where(Document.client_id == client_id, Document.sha256 == sha))
            if existing:
                results.append({"filename": name, "document_id": existing.id, "status": existing.status,
                                "duplicate": True})
                continue
            cap = settings.max_pdfs_per_client if mime == PDF else settings.max_images_per_client
            count = db.scalar(select(func.count()).select_from(Document).where(
                Document.client_id == client_id, (Document.mime == PDF) == (mime == PDF)))
            if count >= cap:
                rejection = Rejection("workspace_limit", f"Workspace already holds {cap} {'PDFs' if mime == PDF else 'images'}")
        if rejection:
            results.append({"filename": name, "document_id": None, "status": "rejected",
                            "duplicate": False, "error": {"code": rejection.code, "message": rejection.message}})
            continue
        storage.save(client.firm_id, client_id, sha, data)
        doc = Document(firm_id=client.firm_id, client_id=client_id, filename=name, sha256=sha,
                       mime=mime, size=len(data), uploaded_by=user.id)
        db.add(doc)
        try:
            db.flush()
            queue.enqueue(db, doc, "extract")
            db.commit()
        except IntegrityError:  # concurrent identical upload won the race
            db.rollback()
            existing = db.scalar(select(Document).where(Document.client_id == client_id, Document.sha256 == sha))
            results.append({"filename": name, "document_id": existing.id, "status": existing.status,
                            "duplicate": True})
            continue
        results.append({"filename": name, "document_id": doc.id, "status": doc.status, "duplicate": False})
    if results and all(r["status"] == "rejected" for r in results):
        raise HTTPException(422, {"message": "No file was accepted", "results": results})
    return {"results": results}


@router.get("/clients/{client_id}/documents")
def list_documents(client_id: str, user: User = Depends(get_current_user), db: Session = Depends(get_db)):
    guard.require_client_access(db, user, client_id)
    rows = db.scalars(select(Document).where(Document.client_id == client_id).order_by(Document.created_at.desc()))
    return [_doc(d) for d in rows]


@router.get("/documents/{document_id}")
def get_document(document_id: str, user: User = Depends(get_current_user), db: Session = Depends(get_db)):
    doc = _load(db, user, document_id)
    jobs = db.scalars(select(Job).where(Job.document_id == doc.id).order_by(Job.created_at))
    return {**_doc(doc), "jobs": [
        {"stage": j.stage, "state": j.state, "attempts": j.attempts,
         "max_attempts": j.max_attempts, "last_error": j.last_error} for j in jobs]}


@router.post("/documents/{document_id}/retry")
def retry(document_id: str, user: User = Depends(get_current_user), db: Session = Depends(get_db)):
    doc = _load(db, user, document_id)
    if not queue.retry_failed(db, doc):
        raise HTTPException(409, "Only failed documents can be retried")
    return _doc(doc)
