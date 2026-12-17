"""Output validation: every citation must point at something real."""
import re

from app.extraction.schema import Cited, ExtractionResult, Warning


def _squash(s: str) -> str:
    return re.sub(r"\s+", "", s).lower()


def iter_cited(result: ExtractionResult):
    inv = result.invoice
    if inv:
        for c in (inv.vendor, inv.invoice_number, inv.date, inv.currency, inv.displayed_total):
            if c:
                yield c
        for p in inv.parties.values():
            for c in (p.name, p.gstin, *p.fields.values()):
                if c:
                    yield c
        for r in inv.references:
            yield r.value
        for it in inv.line_items:
            for c in (it.description, it.sku, it.hsn, it.quantity, it.uom, it.unit_price, it.gst_rate, it.amount):
                if c:
                    yield c
        for s in inv.summary_lines:
            yield s.amount
    if result.registration:
        for c in (result.registration.name, result.registration.gstin, *result.registration.fields.values()):
            if c:
                yield c
    for kv in result.key_values:
        yield kv.value


def validate_sources(result: ExtractionResult) -> list[Warning]:
    """Returns a warning per citation whose page/bbox/text anchor does not check out. Expected to be empty."""
    bad: list[Warning] = []
    texts = {p.page_no: _squash(p.text) for p in result.pages}
    for c in iter_cited(result):
        s = c.source
        if s is None:
            continue
        problem = None
        if not (1 <= s.page <= result.page_count):
            problem = f"page {s.page} does not exist"
        elif not (0 <= s.bbox[0] < s.bbox[2] <= 1.0001 and 0 <= s.bbox[1] < s.bbox[3] <= 1.0001):
            problem = f"bbox {s.bbox} is not a valid normalised box"
        elif s.text and _squash(s.text) not in texts[s.page]:
            problem = f"text anchor {s.text!r} not found on page {s.page}"
        if problem:
            bad.append(Warning(code="source_check_failed", message=problem, page=s.page, source=s))
    return bad
