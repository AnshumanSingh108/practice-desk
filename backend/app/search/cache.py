"""Answer cache. Scope = (client workspace, index_version, embedding model, normalised question).
Access is checked by the router BEFORE the lookup, and the key contains the client id, so one workspace can never
be served another's answer. Indexing a new document bumps index_version, which orphans every older entry."""
import hashlib
import re
from datetime import datetime, timedelta, timezone

from sqlalchemy.orm import Session

from app.config import settings
from app.db.models import AnswerCache, Client
from app.indexing import embedder

ANSWER_LOGIC_VERSION = "2"  # bump when answer.py changes behaviour


def normalise(q: str) -> str:
    return " ".join(re.sub(r"[^a-z0-9%.]+", " ", q.lower()).split())


def key_for(client: Client, question: str, document_id: str | None = None) -> str:
    raw = "|".join([client.firm_id, client.id, str(client.index_version), embedder.model_id(),
                    ANSWER_LOGIC_VERSION, document_id or "*", normalise(question)])
    return hashlib.sha256(raw.encode()).hexdigest()


def get(db: Session, client: Client, question: str, document_id: str | None = None) -> dict | None:
    row = db.get(AnswerCache, key_for(client, question, document_id))
    if row is None or row.client_id != client.id:
        return None
    created = row.created_at if row.created_at.tzinfo else row.created_at.replace(tzinfo=timezone.utc)
    if datetime.now(timezone.utc) - created > timedelta(seconds=settings.cache_ttl_seconds):
        return None
    row.hits += 1
    db.commit()
    return row.response


def put(db: Session, client: Client, question: str, response: dict, document_id: str | None = None) -> None:
    key = key_for(client, question, document_id)
    row = db.get(AnswerCache, key)
    now = datetime.now(timezone.utc)
    if row is None:
        db.add(AnswerCache(key=key, firm_id=client.firm_id, client_id=client.id, index_version=client.index_version,
                           question=question[:1000], response=response, hits=0, created_at=now))
    else:
        row.response, row.created_at, row.hits = response, now, 0
    db.commit()
