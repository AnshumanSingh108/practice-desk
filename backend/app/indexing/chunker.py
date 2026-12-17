"""Extraction result -> retrievable chunks, each with page range + bbox so answers can cite it.

Strategy (decided from the real documents):
  * Clause-structured documents (agreements: "13. Schedule C ...", "13.2 Operative requirement ...") are cut at
    clause boundaries. Every chunk carries its section path, e.g.
        "Vendor Service Agreement > 13. Schedule C: temperature-controlled shipments > 13.2 Operative requirement"
    so a rule buried on page 13 is retrievable by its heading and not only by its words. Clauses can run across
    a page break; page_start/page_end record that.
  * Long clauses are split into sentence windows (<= MAX_CHARS) that keep the same path.
  * Every table row is its own chunk ("Header: value | Header: value"): a row is the unit people ask about.
  * Summary rows ("Total: 1,234.00") and a synthesised invoice summary are chunks too.
  * Repeated page furniture (running headers/footers, "Page 3 of 24") is left OUT of chunks; it stays in the
    transcription. Otherwise it would match every query and bury real content.
"""
import re
from dataclasses import dataclass, field

from app.extraction.schema import ExtractionResult

MAX_CHARS = 800
FURNITURE_BAND = 0.07
_SECTION = re.compile(r"^(\d{1,2})\.\s+\S")
_CLAUSE = re.compile(r"^(\d{1,2}\.\d{1,2})\s+\S")
# not after "Section 01." / "No. 5." style references: those are not sentence ends
_XREF_END = re.compile(r"\b(section|sections|clause|clauses|schedule|article|annex|paragraph|under|per)$", re.I)
_SENT = re.compile(r"(?<=[.!?])(?<!Section \d\.)(?<!Section \d\d\.)\s+")


@dataclass
class ChunkDraft:
    kind: str  # clause | text | table_row | summary | invoice_summary
    text: str
    page_start: int
    page_end: int
    bbox: tuple | None
    section_path: str = ""
    clause_ref: str | None = None

    @property
    def embed_text(self) -> str:
        return f"{self.section_path}\n{self.text}" if self.section_path else self.text


@dataclass
class _Ln:
    text: str
    page: int
    bbox: tuple


@dataclass
class _State:
    title: str = ""
    section: str = ""
    clause: str = ""
    clause_ref: str | None = None
    lines: list = field(default_factory=list)

    def path(self) -> str:
        return " > ".join(p for p in (self.title, self.section, self.clause) if p)


def _norm(t: str) -> str:
    return re.sub(r"\d+", "#", t.strip().lower())


def furniture_lines(result: ExtractionResult) -> set[str]:
    """Normalised texts that sit in the top/bottom band of >= 2 pages (and >= 3 pages overall)."""
    if len(result.pages) < 3:
        return set()
    seen: dict[str, set[int]] = {}
    for p in result.pages:
        for b in p.blocks:
            for ln in b.lines:
                y0, y1 = ln.bbox[1], ln.bbox[3]
                if y1 <= FURNITURE_BAND or y0 >= 1 - FURNITURE_BAND:
                    seen.setdefault(_norm(ln.text), set()).add(p.page_no)
    return {t for t, pgs in seen.items() if len(pgs) >= max(2, len(result.pages) // 3)}


def _union(boxes) -> tuple | None:
    boxes = [b for b in boxes if b]
    if not boxes:
        return None
    return (min(b[0] for b in boxes), min(b[1] for b in boxes), max(b[2] for b in boxes), max(b[3] for b in boxes))


def _windows(lines: list[_Ln]) -> list[tuple[str, list[_Ln]]]:
    """Join lines, split into sentence windows <= MAX_CHARS, remembering which lines each window touches."""
    text, spans = "", []
    for ln in lines:
        start = len(text) + (1 if text else 0)
        text = f"{text} {ln.text}" if text else ln.text
        spans.append((start, len(text), ln))
    if len(text) <= MAX_CHARS:
        return [(text, lines)] if text.strip() else []
    out, cur_start, pos = [], 0, 0
    pieces = []
    for m in _SENT.finditer(text):
        pieces.append((pos, m.start()))
        pos = m.end()
    pieces.append((pos, len(text)))
    win_s, win_e = pieces[0][0], pieces[0][0]
    for s, e in pieces:
        if e - win_s > MAX_CHARS and win_e > win_s:
            out.append((win_s, win_e))
            win_s = s
        win_e = e
    out.append((win_s, win_e))
    res = []
    for s, e in out:
        touched = [ln for a, b, ln in spans if a < e and b > s]
        res.append((text[s:e].strip(), touched or lines[:1]))
    return [r for r in res if r[0]]


def chunk(result: ExtractionResult) -> list[ChunkDraft]:
    furn = furniture_lines(result)
    first_text = next((ln.text for p in result.pages for b in p.blocks if b.kind == "text" for ln in b.lines
                       if _norm(ln.text) not in furn), "")
    # clause mode only when the document really is numbered like an agreement
    n_clause = sum(1 for p in result.pages for b in p.blocks if b.kind == "text" for ln in b.lines
                   if _CLAUSE.match(ln.text.strip()))
    clause_mode = n_clause >= 3
    out: list[ChunkDraft] = []
    st = _State(title=first_text if clause_mode else "")

    def flush(kind_default: str) -> None:
        if not st.lines:
            return
        kind = "clause" if (clause_mode and (st.clause or st.section)) else kind_default
        for text, lns in _windows(st.lines):
            pages = [l.page for l in lns]
            first_page = min(pages)
            out.append(ChunkDraft(kind, text, first_page, max(pages),
                                  _union(l.bbox for l in lns if l.page == first_page),
                                  st.path() if clause_mode else "", st.clause_ref))
        st.lines = []

    for p in result.pages:
        for b in p.blocks:
            if b.kind == "text":
                if not clause_mode:
                    st.lines = [_Ln(l.text, p.page_no, tuple(l.bbox)) for l in b.lines if _norm(l.text) not in furn and l.text.strip()]
                    flush("text")
                    continue
                for l in b.lines:
                    t = l.text.strip()
                    if not t or _norm(t) in furn:
                        continue
                    cm, sm = _CLAUSE.match(t), _SECTION.match(t)
                    if (cm or sm) and st.lines and _XREF_END.search(st.lines[-1].text.strip()):
                        cm = sm = None  # a wrapped cross-reference ("...in Section" / "01. An incident..."), not a heading
                    if cm:
                        flush("clause")
                        st.clause, st.clause_ref = t[:80], cm.group(1)
                    elif sm:
                        flush("clause")
                        st.section, st.clause, st.clause_ref = t[:100], "", sm.group(1)
                    st.lines.append(_Ln(t, p.page_no, tuple(l.bbox)))
            elif b.kind == "table" and b.table:
                flush("text")
                hdr = b.table.header
                for i, row in enumerate(b.table.rows):
                    cells = [(hdr[j] if j < len(hdr) else "", c.text.strip()) for j, c in enumerate(row)]
                    cells = [(h, v) for h, v in cells if v]
                    if not cells:
                        continue
                    text = " | ".join(f"{h}: {v}" if h else v for h, v in cells)
                    out.append(ChunkDraft("table_row", text, p.page_no, p.page_no,
                                          _union(c.bbox for c in row) or tuple(b.bbox),
                                          st.path() if clause_mode else "", st.clause_ref))
            elif b.kind == "summary" and b.summary:
                flush("text")
                for s in b.summary:
                    out.append(ChunkDraft("summary", f"{s.label}: {s.amount}", p.page_no, p.page_no, tuple(s.bbox)))
        flush("text")

    out.extend(_invoice_summary(result))
    return [c for c in out if c.text.strip()]


_ROLE_LABEL = {"seller": "Seller", "bill_to": "Bill-to party (customer billed)", "ship_to": "Ship-to party (delivery)",
               "manufacturer": "Manufacturer", "registrant": "GST registrant"}


def _party_chunks(result: ExtractionResult, context: str) -> list[ChunkDraft]:
    """One chunk per role, so "who is the manufacturer?" and "who is the seller?" hit different passages and a role
    the document does not establish is simply absent (or says its GSTIN is not stated), never inferred."""
    parties = dict(result.invoice.parties) if result.invoice else {}
    if result.registration:
        parties.setdefault("registrant", result.registration)
    out = []
    for role, p in parties.items():
        name = p.name.value if p.name and p.name.value else None
        gstin = p.gstin.value if p.gstin and p.gstin.value else None
        if not (name or gstin):
            continue
        anchor = (p.name.source if p.name and p.name.source else None) or (p.gstin.source if p.gstin else None)
        if not anchor:
            continue
        text = f"{_ROLE_LABEL.get(role, role)}{context}: {name or 'name not stated'}; GSTIN: {gstin or 'not stated on the document'}"
        if gstin and p.gstin_format_valid is False:
            text += " (does not match the GSTIN format; needs review)"
        out.append(ChunkDraft("party", text, anchor.page, anchor.page, tuple(anchor.bbox)))
    return out


def _invoice_summary(result: ExtractionResult) -> list[ChunkDraft]:
    inv = result.invoice
    if not inv:
        return _party_chunks(result, " on this document")
    bits = [f"{inv.doc_type.replace('_', ' ')}"]
    anchor = None
    for label, c in (("vendor", inv.vendor), ("number", inv.invoice_number), ("date", inv.date),
                     ("total", inv.displayed_total)):
        if c and c.value:
            bits.append(f"{label} {c.value}")
            anchor = anchor or c.source
    for r in inv.references:
        if r.value.value:
            bits.append(f"{r.label} {r.value.value}")
    context = f" on {inv.doc_type.replace('_', ' ')} {inv.invoice_number.value}" if inv.invoice_number and inv.invoice_number.value else " on this invoice"
    if inv.vendor and inv.vendor.value:
        context += f" (vendor on the invoice: {inv.vendor.value})"
    out = _party_chunks(result, context)
    if len(bits) >= 2 and anchor:
        out.append(ChunkDraft("invoice_summary", "; ".join(bits), anchor.page, anchor.page, tuple(anchor.bbox)))
    return out
