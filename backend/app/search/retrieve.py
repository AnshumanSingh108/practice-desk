"""Hybrid retrieval: vector similarity + keyword match fused by reciprocal rank, always inside ONE workspace and
only over documents whose status is 'ready'.

Postgres uses the pgvector HNSW index and the tsvector GIN index. SQLite (tests) scores in Python.
"""
import math
from dataclasses import dataclass

from sqlalchemy import select, text
from sqlalchemy.orm import Session

from app.config import settings
from app.db.models import READY, Chunk, Document
from app.indexing import embedder
from app.search import terms as T

POOL = 40
RRF_K = 60


@dataclass
class Hit:
    chunk: Chunk
    filename: str
    similarity: float  # cosine, 0 when unavailable
    score: float  # fused rank score (higher = better)


def _cos(a, b) -> float:
    return sum(x * y for x, y in zip(a, b)) / ((math.sqrt(sum(x * x for x in a)) * math.sqrt(sum(y * y for y in b))) or 1.0)


def retrieve(db: Session, client_id: str, query: str, k: int | None = None, document_id: str | None = None) -> list[Hit]:
    k = k or settings.search_top_k
    qterms = T.content_terms(query)
    qvec = embedder.embed_query(query)
    if db.get_bind().dialect.name == "postgresql":
        vec_ids, kw_ids, sims = _pg(db, client_id, qvec, qterms, document_id)
    else:
        vec_ids, kw_ids, sims = _py(db, client_id, qvec, qterms, document_id)
    fused: dict[str, float] = {}
    for ids in (vec_ids, kw_ids):
        for rank, cid in enumerate(ids):
            fused[cid] = fused.get(cid, 0.0) + 1.0 / (RRF_K + rank + 1)
    top = sorted(fused, key=fused.get, reverse=True)[:k]
    if not top:
        return []
    rows = db.execute(select(Chunk, Document.filename).join(Document, Document.id == Chunk.document_id)
                      .where(Chunk.id.in_(top), Chunk.client_id == client_id)).all()
    by_id = {c.id: (c, f) for c, f in rows}
    return [Hit(by_id[i][0], by_id[i][1], sims.get(i, 0.0), fused[i]) for i in top if i in by_id]


def _pg(db, client_id, qvec, qterms, document_id):
    base = ("FROM chunks c JOIN documents d ON d.id = c.document_id "
            "WHERE c.client_id = :cid AND d.client_id = :cid AND d.status = :ready"
            + (" AND c.document_id = :did" if document_id else ""))
    p = {"cid": client_id, "ready": READY, "lim": POOL, **({"did": document_id} if document_id else {})}
    v = db.execute(text(f"SELECT c.id, 1 - (c.embedding <=> CAST(:q AS vector)) {base} "
                        "ORDER BY c.embedding <=> CAST(:q AS vector) LIMIT :lim"), {**p, "q": str(qvec)}).all()
    kw = []
    safe = [t for t in qterms if t.isalnum()]
    if safe:
        kw = db.execute(text(f"SELECT c.id {base} AND c.tsv @@ to_tsquery('english', :tq) "
                             "ORDER BY ts_rank_cd(c.tsv, to_tsquery('english', :tq)) DESC LIMIT :lim"),
                        {**p, "tq": " | ".join(safe)}).all()
    return [r[0] for r in v], [r[0] for r in kw], {r[0]: float(r[1]) for r in v}


def _py(db, client_id, qvec, qterms, document_id):
    q = (select(Chunk).join(Document, Document.id == Chunk.document_id)
         .where(Chunk.client_id == client_id, Document.client_id == client_id, Document.status == READY))
    if document_id:
        q = q.where(Chunk.document_id == document_id)
    rows = db.scalars(q).all()
    sims = {c.id: _cos(qvec, c.embedding) for c in rows if c.embedding}
    vec_ids = sorted(sims, key=sims.get, reverse=True)[:POOL]
    cov = {c.id: T.coverage(qterms, c.section_path + " " + c.text) for c in rows}
    kw_ids = sorted((i for i in cov if cov[i] > 0), key=cov.get, reverse=True)[:POOL]
    return vec_ids, kw_ids, sims
