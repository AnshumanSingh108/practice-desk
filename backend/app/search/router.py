from fastapi import APIRouter, Depends, HTTPException, Query
from pydantic import BaseModel, Field
from sqlalchemy import select
from sqlalchemy.orm import Session

from app.auth.deps import get_current_user
from app.db.base import get_db
from app.db.models import ChatMessage, ChatSession, Document, User
from app.search import cache, terms as T
from app.search.answer import _cite, answer
from app.search.retrieve import retrieve
from app.tenancy import guard

router = APIRouter(tags=["search"])


class ChatIn(BaseModel):
    question: str = Field(min_length=2, max_length=1000)
    session_id: str | None = None
    document_id: str | None = None  # None = all ready documents in the workspace


def _scope(db: Session, client_id: str, document_id: str | None) -> str | None:
    """A document filter must belong to the same workspace, otherwise it looks like it does not exist."""
    if document_id is None:
        return None
    d = db.get(Document, document_id)
    if d is None or d.client_id != client_id:
        raise guard.not_found()
    return document_id


def _session(db: Session, user: User, client_id: str, session_id: str) -> ChatSession:
    s = db.get(ChatSession, session_id)
    # a chat is private to its owner and bound to one workspace; anything else looks like it does not exist
    if s is None or s.user_id != user.id or s.client_id != client_id:
        raise guard.not_found()
    return s


@router.get("/clients/{client_id}/search")
def search(client_id: str, q: str = Query(min_length=2, max_length=500), document_id: str | None = None,
           user: User = Depends(get_current_user), db: Session = Depends(get_db)):
    """Raw evidence search (no answer): ranked passages with page + bbox."""
    guard.require_client_access(db, user, client_id)
    hits = retrieve(db, client_id, q, document_id=_scope(db, client_id, document_id))
    return {"query": q, "results": [{**_cite(h, h.chunk.text), "kind": h.chunk.kind, "score": round(h.score, 4)}
                                    for h in hits]}


@router.post("/clients/{client_id}/chat")
def chat(client_id: str, body: ChatIn, user: User = Depends(get_current_user), db: Session = Depends(get_db)):
    client = guard.require_client_access(db, user, client_id)  # BEFORE touching the cache
    if body.session_id:
        sess = _session(db, user, client_id, body.session_id)
    else:
        sess = ChatSession(firm_id=client.firm_id, client_id=client_id, user_id=user.id, title=body.question[:80])
        db.add(sess)
        db.flush()
    doc_scope = _scope(db, client_id, body.document_id)
    question = body.question.strip()
    effective = question
    if len(T.content_terms(question)) <= 2:  # terse follow-up ("and the total?"): borrow the previous question
        prev = db.scalar(select(ChatMessage.content).where(ChatMessage.session_id == sess.id, ChatMessage.role == "user")
                         .order_by(ChatMessage.created_at.desc()).limit(1))
        if prev:
            effective = f"{prev} {question}"
    result = cache.get(db, client, effective, doc_scope)
    cached = result is not None
    if result is None:
        result = answer(db, client_id, effective, doc_scope)
        cache.put(db, client, effective, result, doc_scope)
    db.add(ChatMessage(session_id=sess.id, role="user", content=question))
    db.add(ChatMessage(session_id=sess.id, role="assistant", content=result["answer"], result=result))
    db.commit()
    return {"session_id": sess.id, "question": question, "cached": cached, **result}


@router.get("/clients/{client_id}/chat/sessions")
def sessions(client_id: str, user: User = Depends(get_current_user), db: Session = Depends(get_db)):
    guard.require_client_access(db, user, client_id)
    rows = db.scalars(select(ChatSession).where(ChatSession.client_id == client_id, ChatSession.user_id == user.id)
                      .order_by(ChatSession.created_at.desc()))
    return [{"id": s.id, "title": s.title, "created_at": s.created_at} for s in rows]


@router.get("/clients/{client_id}/chat/sessions/{session_id}")
def session_messages(client_id: str, session_id: str, user: User = Depends(get_current_user),
                     db: Session = Depends(get_db)):
    guard.require_client_access(db, user, client_id)
    s = _session(db, user, client_id, session_id)
    msgs = db.scalars(select(ChatMessage).where(ChatMessage.session_id == s.id).order_by(ChatMessage.created_at))
    return {"id": s.id, "title": s.title,
            "messages": [{"role": m.role, "content": m.content, "result": m.result, "created_at": m.created_at}
                         for m in msgs]}
