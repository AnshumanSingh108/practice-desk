"""Rule-based document understanding on top of the page layout (no layout is hard-coded to the demo files).

- key/value lines ("Label: value") anywhere become `key_values`
- headed boxes (SUPPLIER / BILL TO / CONSIGNEE ...) become parties; the label decides the role, never the position
- the first table that has a description-like and an amount-like column becomes the line items
- "<label> ... <amount>" rows become summary lines (subtotal / tax / charge / total ...)
- every field carries a Source (document, 1-based page, bbox, verbatim text anchor); nothing is invented:
  a value that is not on the page stays null, and a mismatch is reported, never corrected.
"""
import re
from decimal import Decimal

from app.config import settings
from app.extraction.parse_utils import (
    DATE_IN_TEXT, gstin_candidate, is_valid_gstin, money_str, parse_date, parse_money, parse_qty,
)
from app.extraction.schema import (
    Cited, ExtractionResult, Invoice, KeyValue, LineItem, Party, Reference, Source, Summary, SummaryLine, Warning,
)

_KV = re.compile(r"^(?P<label>[A-Za-z][A-Za-z0-9 /&.#()'\-]{0,44}?)\s*:\s*(?P<value>\S.*)$")
_CURRENCY = re.compile(r"\b(INR|USD|EUR|GBP|AED|SGD)\b|₹")

ROLE_HEADINGS = [
    ("seller", re.compile(r"\b(supplier|seller|vendor|billed from|sold by|issued by)\b", re.I)),
    ("bill_to", re.compile(r"\b(bill(ed)?[ -]to|buyer|customer|sold to)\b", re.I)),
    ("ship_to", re.compile(r"\b(consignee|ship(ped)?[ -]to|deliver(ed)? to)\b", re.I)),
    ("registrant", re.compile(r"\bregistrant\b", re.I)),
]
REFERENCE_LABELS = re.compile(r"original invoice|\bpo\b|purchase|ack|shipment|delivery note|reference|accounts ref|document series", re.I)

COLUMN_ALIASES = [  # first matching canonical field wins; each field is used by one column
    ("sku", re.compile(r"^(sku|item code|code|item no\.?|s\.?\s?no\.?)$", re.I)),
    ("hsn", re.compile(r"^(hsn|sac)", re.I)),
    ("quantity", re.compile(r"^(qty|quantity)", re.I)),
    ("uom", re.compile(r"^(uom|unit)$", re.I)),
    ("unit_price", re.compile(r"unit price|^rate\b|^price|unit rate", re.I)),
    ("gst_rate", re.compile(r"^(gst|igst|tax)\s*(%|rate)?$", re.I)),
    ("amount", re.compile(r"^(amount|taxable|line total|total|value|net amount)", re.I)),
    ("description", re.compile(r"description|particulars|\bitem\b|goods|details|product", re.I)),
]

SUMMARY_KINDS = [
    ("page_subtotal", re.compile(r"^page\s+sub", re.I)),
    ("subtotal", re.compile(r"sub\s*-?total|net taxable|(total|net) taxable|taxable (value|amount)", re.I)),
    ("total", re.compile(r"amount due|grand total|total payable|printed total|invoice total|total amount|net payable|"
                         r"balance due|^total\b|total (invoice|inr)", re.I)),
    ("tax", re.compile(r"\b(igst|cgst|sgst|utgst|gst|tax|vat|cess)\b", re.I)),
    ("discount", re.compile(r"discount|\bless\b", re.I)),
    ("charge", re.compile(r"handling|freight|carriage|shipping|packing|round(ing)?|delivery|insurance|charges?", re.I)),
]
TOL = Decimal("0.011")


def _norm(s: str) -> str:
    return re.sub(r"\s+", " ", s.strip().lower())


class Parser:
    def __init__(self, result: ExtractionResult):
        self.r = result
        self.doc = result.document_id
        self.warnings: list[Warning] = []

    # ---------------------------------------------------------- helpers
    def source(self, page: int, bbox, text: str | None) -> Source:
        return Source(document_id=self.doc, page=page, bbox=tuple(bbox), text=text)

    def cited(self, value, text: str, page: int, bbox, conf=None, raw=None, **kw) -> Cited:
        return Cited(value=value, raw=raw if raw is not None else text, source=self.source(page, bbox, text),
                     confidence=conf, **kw)

    def _words_in(self, page_no: int, bbox) -> list:
        pg = self.r.pages[page_no - 1]
        y0, y1 = bbox[1], bbox[3]
        return sorted((w for w in (pg.words or []) if y0 - 0.004 <= (w[2] + w[4]) / 2 <= y1 + 0.004
                       and bbox[0] - 0.004 <= w[1] and w[3] <= bbox[2] + 0.004), key=lambda w: w[1])

    def value_box(self, page_no: int, line_bbox, value: str):
        """bbox of just the value words inside a line (falls back to the whole line)."""
        toks = value.split()
        ws = self._words_in(page_no, line_bbox)
        for i in range(len(ws) - len(toks) + 1):
            if [w[0] for w in ws[i:i + len(toks)]] == toks:
                seg = ws[i:i + len(toks)]
                conf = [w[5] for w in seg if w[5] is not None]
                raw = " ".join((w[6] if len(w) > 6 and w[6] else w[0]) for w in seg)
                return (min(w[1] for w in seg), min(w[2] for w in seg), max(w[3] for w in seg), max(w[4] for w in seg)), \
                    (sum(conf) / len(conf) if conf else None), raw
        return tuple(line_bbox), None, value

    # ---------------------------------------------------------- key values
    def kv_lines(self):
        for pg in self.r.pages:
            for bi, b in enumerate(pg.blocks):
                if b.kind != "text":
                    continue
                for li, line in enumerate(b.lines):
                    if line.handwritten:
                        continue
                    for seg in (s for s in line.text.split(" | ")):
                        m = _KV.match(seg.strip())
                        if m:
                            yield pg.page_no, bi, li, line, m.group("label").strip(), m.group("value").strip()

    def kv_cited(self, page, line, value):
        box, conf, raw = self.value_box(page, line.bbox, value)
        c = self.cited(value, value, page, box, conf=None if conf is None else round(conf, 1), raw=raw if raw != value else None)
        if conf is not None and conf < settings.ocr_low_conf:
            c.needs_review, c.note = True, "Low OCR confidence"
        return c

    # ---------------------------------------------------------- parties
    def gstin_cited(self, page, line, value) -> tuple[Cited, bool]:
        c = self.kv_cited(page, line, value)
        v = value.strip().upper()
        ok = is_valid_gstin(v)
        if ok:
            c.value = v
        else:
            c.value, c.needs_review = value.strip(), True
            cand = gstin_candidate(v)
            c.suggested = cand
            c.note = "Not a valid GSTIN format" + (f"; OCR-style repair would give {cand}" if cand else "")
        if c.raw and c.raw != c.value and ok:  # OCR text was repaired by GSTIN structure
            c.needs_review, c.note = True, f"OCR read {c.raw!r}; repaired by GSTIN structure. Verify against the image"
        return c, ok

    def parties(self) -> dict[str, Party]:
        out: dict[str, Party] = {}
        for pg in self.r.pages:
            for b in pg.blocks:
                if b.kind != "text" or not b.lines:
                    continue
                head = b.lines[0].text
                role = next((r for r, rx in ROLE_HEADINGS if rx.search(head) and len(head) < 40), None)
                if role is None or role in out:
                    continue
                party = Party(role=role)
                free = []
                for line in b.lines[1:]:
                    m = _KV.match(line.text)
                    if not m:
                        free.append(line)
                        continue
                    label, value = _norm(m.group("label")), m.group("value").strip()
                    if "gstin" in label or label in ("gst no", "gst number"):
                        party.gstin, party.gstin_format_valid = self.gstin_cited(pg.page_no, line, value)
                    elif label in ("legal name", "name") and (party.name is None or label == "legal name"):
                        party.name = self.kv_cited(pg.page_no, line, value)
                    elif label == "manufacturer":
                        out.setdefault("manufacturer", Party(role="manufacturer", name=self.kv_cited(pg.page_no, line, value)))
                    else:
                        party.fields[m.group("label").strip()] = self.kv_cited(pg.page_no, line, value)
                if party.name is None and free:  # unlabelled box: first line is the name
                    f = free[0]
                    party.name = self.cited(f.text, f.text, pg.page_no, f.bbox)
                out[role] = party
        return out

    # ---------------------------------------------------------- scalar header facts
    def header(self):
        r = self.r
        first = next((b for pg in r.pages[:1] for b in pg.blocks if b.kind == "text"), None)
        head_lines = first.lines[:3] if first else []
        title = " ".join(l.text for l in head_lines)
        doc_type = "credit_note" if re.search(r"credit\s*note", title, re.I) else "invoice"
        number = date = currency = None
        kvs = [(p, _norm(lb), line, v) for p, _, _, line, lb, v in self.kv_lines()]
        for pri in (r"^(tax )?invoice (no|number|#)", r"^(credit note|cn) (no|number)", r"^document no"):
            hit = next((k for k in kvs if re.search(pri, k[1])), None)
            if hit:
                number = self.kv_cited(hit[0], hit[2], hit[3])
                break
        if number is None:
            for l in head_lines:
                m = re.match(r"^(?:tax\s+)?(?:invoice|credit note|bill)\s*(?:no\.?|number|#)?\s*[:\-]?\s*([A-Z0-9][A-Z0-9\-/]{2,})\s*$", l.text.strip(), re.I) \
                    or re.match(r"^([A-Z0-9][A-Z0-9\-/]{2,})\s*\|", l.text.strip())
                if m:
                    box, conf, raw = self.value_box(1, l.bbox, m.group(1))
                    number = self.cited(m.group(1), m.group(1), 1, box, conf=conf)
                    break
        hit = next((k for k in kvs if re.search(r"\bdate\b", k[1]) and parse_date(DATE_IN_TEXT.search(k[3]).group(1) if DATE_IN_TEXT.search(k[3]) else None)), None)
        if hit:
            d = DATE_IN_TEXT.search(hit[3]).group(1)
            box, conf, _ = self.value_box(hit[0], hit[2].bbox, d)
            date = self.cited(parse_date(d), d, hit[0], box, conf=conf)
        else:
            for l in head_lines:
                m = DATE_IN_TEXT.search(l.text)
                if m and parse_date(m.group(1)):
                    box, conf, _ = self.value_box(1, l.bbox, m.group(1).split()[0] if False else m.group(1))
                    date = self.cited(parse_date(m.group(1)), m.group(1), 1, box, conf=conf)
                    break
        hit = next((k for k in kvs if k[1] == "currency"), None)
        if hit and _CURRENCY.search(hit[3]):
            code = _CURRENCY.search(hit[3]).group(0)
            currency = self.cited("INR" if code == "₹" else code, hit[3], hit[0], self.value_box(hit[0], hit[2].bbox, hit[3])[0])
        else:
            for l in head_lines:
                m = _CURRENCY.search(l.text)
                if m:
                    currency = self.cited("INR" if m.group(0) == "₹" else m.group(0), m.group(0), 1, l.bbox)
                    break
        refs, seen = [], set()
        for p, bi, li, line, lb, v in self.kv_lines():
            if REFERENCE_LABELS.search(lb) and (lb.lower(), v) not in seen:  # headers repeat on every page
                seen.add((lb.lower(), v))
                refs.append(Reference(label=lb, value=self.kv_cited(p, line, v)))
        return doc_type, number, date, currency, refs

    # ---------------------------------------------------------- line items
    def line_items(self) -> list[LineItem]:
        items: list[LineItem] = []
        for pg in self.r.pages:
            for b in pg.blocks:
                if b.kind != "table" or not b.table:
                    continue
                cols: dict[int, str] = {}
                for i, h in enumerate(b.table.header):
                    for canon, rx in COLUMN_ALIASES:
                        if canon not in cols.values() and rx.search(_norm(h)):
                            cols[i] = canon
                            break
                if "amount" not in cols.values() or not ({"description", "sku"} & set(cols.values())):
                    continue
                for ri, row in enumerate(b.table.rows, start=len(items) + 1):
                    items.append(self._row(pg.page_no, ri, row, cols))
        return items

    def _cell_cited(self, page, cell, value, **kw) -> Cited | None:
        if cell is None or not cell.text.strip():
            return None
        c = self.cited(value, cell.text, page, cell.bbox, conf=cell.confidence, **kw)
        if cell.confidence is not None and cell.confidence < settings.ocr_low_conf:
            c.needs_review, c.note = True, "Low OCR confidence"
        return c

    def _row(self, page, ri, row, cols) -> LineItem:
        cell = {canon: row[i] for i, canon in cols.items() if i < len(row)}
        box = [c.bbox for c in row if c.bbox]
        rbox = (min(b[0] for b in box), min(b[1] for b in box), max(b[2] for b in box), max(b[3] for b in box))
        item = LineItem(page=page, row_index=ri, source=self.source(page, rbox, " | ".join(c.text for c in row)))
        item.description = self._cell_cited(page, cell.get("description"), (cell["description"].text.strip() if "description" in cell else None))
        item.sku = self._cell_cited(page, cell.get("sku"), cell["sku"].text.strip() if "sku" in cell else None)
        item.hsn = self._cell_cited(page, cell.get("hsn"), cell["hsn"].text.strip() if "hsn" in cell else None)
        uom_from_qty = None
        if "quantity" in cell and cell["quantity"].text.strip():
            q, uom_from_qty = parse_qty(cell["quantity"].text)
            item.quantity = self._cell_cited(page, cell["quantity"], None if q is None else format(q.normalize(), "f"))
            if q is None:
                item.quantity.needs_review, item.quantity.note = True, "Quantity could not be read as a number"
        if "uom" in cell and cell["uom"].text.strip():
            item.uom = self._cell_cited(page, cell["uom"], cell["uom"].text.strip())
        elif uom_from_qty and item.quantity:
            item.uom = Cited(value=uom_from_qty, raw=uom_from_qty, source=item.quantity.source)
        for field in ("unit_price", "amount"):
            if field in cell and cell[field].text.strip():
                v = parse_money(cell[field].text)
                c = self._cell_cited(page, cell[field], money_str(v))
                if v is None:
                    c.needs_review, c.note = True, "Amount could not be read as a number"
                setattr(item, field, c)
        if "gst_rate" in cell and cell["gst_rate"].text.strip():
            t = cell["gst_rate"].text.strip()
            v = parse_money(t.replace("%", ""))
            item.gst_rate = self._cell_cited(page, cell["gst_rate"], None if v is None else format(v.normalize(), "f"))
        self._suggest_and_check(item, page, ri)
        item.needs_review = any(c and c.needs_review for c in (item.description, item.quantity, item.unit_price, item.amount, item.sku))
        return item

    def _suggest_and_check(self, item: LineItem, page: int, ri: int):
        q = Decimal(item.quantity.value) if item.quantity and item.quantity.value else None
        up = parse_money(item.unit_price.value) if item.unit_price else None
        amt = parse_money(item.amount.value) if item.amount else None
        # Missing / unreadable values stay null. When the other two numbers make the missing one derivable we SUGGEST it.
        if q is None and up and amt is not None and up != 0:
            cand = amt / up
            if abs(cand - cand.to_integral_value()) < Decimal("0.005"):
                if item.quantity is None:
                    item.quantity = Cited(value=None, raw=None, source=item.source, needs_review=True,
                                          note="Quantity missing on the page")
                item.quantity.suggested = str(int(cand.to_integral_value()))
                item.quantity.note = (item.quantity.note or "Quantity missing") + "; amount / unit price suggests this value (not applied)"
                item.quantity.needs_review = True
                self.warnings.append(Warning(code="missing_value", message=f"Row {ri} (page {page}): quantity not readable; "
                                             f"amount / unit price suggests {item.quantity.suggested}", page=page, source=item.source,
                                             details={"row": ri, "field": "quantity", "suggested": item.quantity.suggested}))
        if q is not None and up is not None and amt is not None and abs(q * up - amt) > TOL:
            self.warnings.append(Warning(code="row_arithmetic_mismatch", page=page, source=item.source,
                                         message=f"Row {ri} (page {page}): quantity x unit price = {q * up:.2f} but amount shows {amt:.2f}",
                                         details={"row": ri, "quantity": str(q), "unit_price": str(up), "amount": str(amt)}))

    # ---------------------------------------------------------- summary + reconciliation
    def summary_lines(self) -> list[SummaryLine]:
        out = []
        for pg in self.r.pages:
            for b in pg.blocks:
                if b.kind != "summary" or not b.summary:
                    continue
                for s in b.summary:
                    kind = next((k for k, rx in SUMMARY_KINDS if rx.search(s.label)), "other")
                    v = parse_money(s.amount)
                    c = self.cited(money_str(v), s.raw, pg.page_no, s.bbox)
                    out.append(SummaryLine(label=s.label, kind=kind, amount=c, page=pg.page_no))
        return out

    def reconcile(self, inv: Invoice):
        rows_total = Decimal(0)
        incomplete = 0
        by_page: dict[int, Decimal] = {}
        for it in inv.line_items:
            a = parse_money(it.amount.value) if it.amount else None
            if a is None or it.needs_review:
                incomplete += 1
            if a is not None:
                rows_total += a
                by_page[it.page] = by_page.get(it.page, Decimal(0)) + a
        inv.computed = {"rows_total": money_str(rows_total) if inv.line_items else None,
                        "rows_with_missing_or_review_values": str(incomplete)}
        hint = {"rows_needing_review": incomplete}
        sums = [s for s in inv.summary_lines if parse_money(s.amount.value) is not None]
        totals = [s for s in sums if s.kind == "total"]
        if totals:
            inv.displayed_total = totals[-1].amount
        for s in (x for x in sums if x.kind == "page_subtotal"):
            pt = by_page.get(s.page)
            if pt is not None and abs(pt - parse_money(s.amount.value)) > TOL:
                self.warnings.append(Warning(code="page_subtotal_mismatch", page=s.page, source=s.amount.source,
                    message=f"Page {s.page}: rows add up to {pt:.2f} but the page subtotal shows {parse_money(s.amount.value):.2f}",
                    details={"computed": money_str(pt), "displayed": s.amount.value, **hint}))
        subs = [s for s in sums if s.kind == "subtotal"]
        base = rows_total
        if inv.line_items and subs:
            sv = parse_money(subs[-1].amount.value)
            base = sv
            if abs(rows_total - sv) > TOL:
                self.warnings.append(Warning(code="rows_vs_subtotal_mismatch", page=subs[-1].page, source=subs[-1].amount.source,
                    message=f"Line items add up to {rows_total:.2f} but the subtotal shows {sv:.2f}",
                    details={"computed": money_str(rows_total), "displayed": subs[-1].amount.value, **hint}))
        if inv.displayed_total is not None and inv.line_items:
            add = sum((parse_money(s.amount.value) for s in sums if s.kind in ("tax", "charge")), Decimal(0))
            sub = sum((parse_money(s.amount.value) for s in sums if s.kind == "discount"), Decimal(0))
            expected = base + add - abs(sub)
            shown = parse_money(inv.displayed_total.value)
            inv.computed["expected_total"] = money_str(expected)
            if abs(expected - shown) > TOL:
                self.warnings.append(Warning(code="total_mismatch", page=inv.displayed_total.source.page, source=inv.displayed_total.source,
                    message=f"Displayed total {shown:.2f} does not match the extracted rows"
                            f"{' + taxes/charges' if add or sub else ''}: {expected:.2f} (difference {shown - expected:+.2f}). "
                            "Nothing was corrected.",
                    details={"displayed": money_str(shown), "computed": money_str(expected), "rows_total": money_str(rows_total),
                             "difference": f"{shown - expected:+.2f}", **hint}))
        elif inv.line_items and inv.displayed_total is None:
            self.warnings.append(Warning(code="total_not_found", severity="info", message="No displayed total was found to check the rows against"))

    # ---------------------------------------------------------- whole document
    def run(self) -> None:
        r = self.r
        r.key_values = [KeyValue(label=lb, value=self.kv_cited(p, line, v), page=p)
                        for p, _, _, line, lb, v in list(self.kv_lines())[:300]]
        parties = self.parties()
        items = self.line_items()
        sums = self.summary_lines()
        head_text = " ".join(l.text for pg in r.pages[:1] for b in pg.blocks[:2] for l in b.lines[:4]).lower()
        if "registrant" in parties and not items:
            r.doc_type = "gst_registration"
            r.registration = parties["registrant"]
            return
        looks_invoice = items and ("invoice" in head_text or "credit note" in head_text or sums)
        if not looks_invoice:
            r.doc_type = "register" if re.search(r"\bregister\b|\bexport\b", head_text) and any(
                b.kind == "table" for pg in r.pages for b in pg.blocks) else "document"
            return
        doc_type, number, date, currency, refs = self.header()
        inv = Invoice(doc_type=doc_type, invoice_number=number, date=date, currency=currency, references=refs,
                      parties=parties, line_items=items, summary_lines=sums)
        if "seller" in parties and parties["seller"].name:
            inv.vendor = parties["seller"].name
        self.reconcile(inv)
        for role, p in parties.items():
            if p.gstin and p.gstin_format_valid is False:
                self.warnings.append(Warning(code="gstin_format_invalid", severity="info", page=p.gstin.source.page, source=p.gstin.source,
                                             message=f"{role} GSTIN {p.gstin.value!r} does not match the GSTIN format"
                                                     + (f"; suggested {p.gstin.suggested}" if p.gstin.suggested else "")))
        for fld, label in ((inv.invoice_number, "invoice number"), (inv.date, "date"), (inv.currency, "currency"), (inv.vendor, "vendor")):
            if fld is None:
                self.warnings.append(Warning(code="field_not_found", severity="info", message=f"{label} not found on the document"))
        r.doc_type = doc_type
        r.invoice = inv


def parse(result: ExtractionResult) -> None:
    p = Parser(result)
    p.run()
    result.warnings += p.warnings
