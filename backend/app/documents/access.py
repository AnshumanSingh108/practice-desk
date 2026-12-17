from sqlalchemy.orm import Session

from app.db.models import Document, User
from app.tenancy import guard


def load_document(db: Session, user: User, document_id: str) -> Document:
    """Every document-scoped route goes through here: the document's client must be accessible to the caller.
    Unknown id, other firm and unassigned client all look the same: 404."""
    doc = db.get(Document, document_id)
    if doc is None:
        raise guard.not_found()
    guard.require_client_access(db, user, doc.client_id)
    return doc
