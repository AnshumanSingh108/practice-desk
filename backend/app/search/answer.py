"""Grounded, extractive answers with an honest "Not found".

No generative model is involved, so nothing can be invented: an answer is one or two sentences copied from a
retrieved chunk, and every answer carries citations (document, page, bbox, quote). A question is answered only if
  1. a chunk contains >= min_term_coverage of the question's content terms, and
  2. (real embedding model) that chunk is at least min_similarity close, and
  3. the chunk holds a sentence that speaks about those terms, is not a disclaimer ("it does not state the
     filing deadline"), and, for deadline/amount/date questions, actually states a value.
Otherwise: found=false and no citations. The caller must already have checked access to client_id.
"""
import math
import re

from sqlalchemy.orm import Session

from app.config import settings
from app.search import terms as T
from app.search.retrieve import Hit, retrieve

NOT_FOUND = "Not found in the documents uploaded for this client."
_SENT = re.compile(r"(?<=[.!?])(?<!Section \d\.)(?<!Section \d\d\.)\s+")
_DISCLAIM = re.compile(r"\b(does not|do not|did not|is not|are not|not itself|cannot|never|no longer|without)\b", re.I)
_OVERRIDE = re.compile(r"\b(overrides?|supersedes?|except|unless|notwithstanding|subject to)\b", re.I)
_NUMERIC_Q = re.compile(r"\b(how (many|much|long)|deadline|within|days?|amount|total|rate|when|date|limit)\b", re.I)
_HAS_NUM = re.compile(r"\d")
_ROW_KINDS = ("table_row", "summary", "invoice_summary")


def _sentences(h: Hit) -> list[str]:
    if h.chunk.kind in _ROW_KINDS:
        return [h.chunk.text]
    return [s.strip() for s in _SENT.split(h.chunk.text) if s.strip()]


def _own_text(h: Hit) -> str:
    """The chunk's own subject matter: a sentence like "this overrides the standard shipment deadline" only names
    something ELSE, so it must not make the clause look like it is about standard shipments."""
    own = [s for s in _sentences(h) if not _OVERRIDE.search(s)] if h.chunk.kind not in _ROW_KINDS else [h.chunk.text]
    return h.chunk.section_path + " " + " ".join(own or _sentences(h))


def _cov(qterms: list[str], h: Hit) -> float:
    return T.coverage(qterms, _own_text(h))


def _pick(qterms: list[str], q: str, h: Hit) -> list[str] | None:
    sents = _sentences(h)
    want_num = bool(_NUMERIC_Q.search(q))
    need = max(1, math.ceil(0.4 * len(qterms)), min(2, len(qterms)))  # one shared word ("vendor") is not evidence
    best, best_s = None, 0.0
    for i, s in enumerate(sents):
        ov = T.coverage(qterms, s) * len(qterms)
        if ov < need or (_DISCLAIM.search(s) and h.chunk.kind not in _ROW_KINDS):
            continue
        if want_num and not _HAS_NUM.search(s):
            continue  # a how-many/when/how-much question needs a sentence that states a value
        score = ov + (0.75 if want_num else 0.0)
        if score > best_s:
            best, best_s = i, score
    if best is None:
        return None
    picked = [sents[best]]
    if best + 1 < len(sents) and _OVERRIDE.search(sents[best + 1]):  # keep a following override/exception
        picked.append(sents[best + 1])
    return picked


def _cite(h: Hit, quote: str) -> dict:
    c = h.chunk
    return {"document_id": c.document_id, "filename": h.filename, "page": c.page_start, "page_end": c.page_end,
            "bbox": c.bbox, "clause_ref": c.clause_ref, "section_path": c.section_path,
            "quote": quote[:400], "similarity": round(h.similarity, 3)}


def answer(db: Session, client_id: str, question: str) -> dict:
    qterms = T.content_terms(question)
    hits = retrieve(db, client_id, question)
    check_sim = settings.embedding_backend == "fastembed"
    ranked = sorted(
        (h for h in hits if _cov(qterms, h) >= settings.min_term_coverage
         and (not check_sim or h.similarity >= settings.min_similarity)),
        key=lambda h: _cov(qterms, h) + h.similarity + 2 * h.score, reverse=True)
    for i, h in enumerate(ranked):
        picked = _pick(qterms, question, h)
        if picked is None:
            continue
        cites = [_cite(h, " ".join(picked))]
        for other in ranked[i + 1:]:  # corroborating evidence from other places (max 3 citations)
            if len(cites) >= 3:
                break
            p2 = _pick(qterms, question, other)
            if p2 and (other.chunk.document_id, other.chunk.page_start) != (h.chunk.document_id, h.chunk.page_start):
                cites.append(_cite(other, " ".join(p2)))
        ref = f" ({h.chunk.clause_ref})" if h.chunk.clause_ref else ""
        return {"found": True, "answer": " ".join(picked) + ref, "citations": cites}
    return {"found": False, "answer": NOT_FOUND, "citations": []}
