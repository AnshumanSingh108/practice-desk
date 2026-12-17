from decimal import Decimal

import pytest

from app.config import settings
from app.extraction import ocr
from app.extraction.parse_utils import gstin_candidate, is_valid_gstin, parse_date, parse_money, parse_qty
from app.extraction.pipeline import extract
from app.extraction.validate import validate_sources
from app.jobs.errors import PermanentError, TransientError
from tests.conftest import fixture_bytes, make_invoice_pdf, need_ocr, upload

PDF = "application/pdf"
COLS = ["Item", "Rate", "Qty", "Total"]
ROWS = [("Brass fittings", "12.50", "8", "100.00"),
        ("Copper wire", "40.00", "", "200.00"),  # quantity missing on the page
        ("Free sample", "0.00", "1", "0.00")]  # a genuine zero
GOOD_SUMMARY = [("Subtotal", "300.00"), ("GST 18%", "54.00"), ("Total payable", "354.00")]


def codes(r):
    return [w.code for w in r.warnings]


# ------------------------------------------------------------- parsing rules
def test_missing_is_not_zero():
    assert parse_money("0.00") == Decimal("0.00")
    assert parse_money("") is None and parse_money("-") is None and parse_money(None) is None
    assert parse_money("(1,234.50)") == Decimal("-1234.50")
    assert parse_qty("45 KG") == (Decimal(45), "KG") and parse_qty("17EA") == (Decimal(17), "EA")
    assert parse_qty("SEA") == (None, None)
    assert parse_date("02 DEC 2026") == "2026-12-02" and parse_date("01/10/2026") == "2026-10-01"


def test_gstin_format_and_structure_repair():
    assert is_valid_gstin("05DEMOX0441J1ZX") and not is_valid_gstin("DEMO-BUYER-NST-441")
    assert gstin_candidate("OSDEMOX0205T1ZX") == "05DEMOX0205T1ZX"  # O->0, S->5 where digits belong
    assert gstin_candidate("DEMO-BUYER-NST-441") is None


# ------------------------------------------------------------- text-layer invoice, unfamiliar layout
def test_invoice_with_unfamiliar_column_order():
    r, _ = extract(make_invoice_pdf(COLS, ROWS, GOOD_SUMMARY), PDF, "D")
    inv = r.invoice
    assert r.doc_type == "invoice" and inv.vendor.value == "Acme Traders"
    assert inv.invoice_number.value == "AT-77" and inv.date.value == "2026-11-05" and inv.currency.value == "INR"
    assert inv.parties["bill_to"].name.value == "Blue Harbour Cafe"
    assert inv.parties["seller"].gstin.value == "27AAPFU0939F1ZV" and inv.parties["seller"].gstin_format_valid
    assert [i.description.value for i in inv.line_items] == ["Brass fittings", "Copper wire", "Free sample"]
    assert [i.amount.value for i in inv.line_items] == ["100.00", "200.00", "0.00"]
    assert inv.displayed_total.value == "354.00" and inv.computed["rows_total"] == "300.00"
    assert "total_mismatch" not in codes(r) and "rows_vs_subtotal_mismatch" not in codes(r)


def test_missing_quantity_stays_null_zero_price_stays_zero():
    inv = extract(make_invoice_pdf(COLS, ROWS, GOOD_SUMMARY), PDF, "D")[0].invoice
    wire, free = inv.line_items[1], inv.line_items[2]
    assert wire.quantity.value is None  # missing, not 0
    assert wire.quantity.suggested == "5" and wire.quantity.needs_review  # amount / unit price: suggested, never applied
    assert free.unit_price.value == "0.00" and free.amount.value == "0.00"  # a real zero is kept as zero


def test_total_mismatch_is_reported_not_corrected():
    r, _ = extract(make_invoice_pdf(COLS, ROWS, [("Subtotal", "300.00"), ("GST 18%", "54.00"), ("Total payable", "360.00")]), PDF, "D")
    w = next(w for w in r.warnings if w.code == "total_mismatch")
    assert w.details["displayed"] == "360.00" and w.details["computed"] == "354.00" and w.details["difference"] == "+6.00"
    assert r.invoice.displayed_total.value == "360.00"  # the page's number is kept
    assert [i.amount.value for i in r.invoice.line_items] == ["100.00", "200.00", "0.00"]  # rows untouched


def test_rows_vs_printed_subtotal_mismatch():
    r, _ = extract(make_invoice_pdf(COLS, ROWS, [("Subtotal", "310.00"), ("Total payable", "310.00")]), PDF, "D")
    assert "rows_vs_subtotal_mismatch" in codes(r)


def test_row_arithmetic_check():
    rows = [("Widget", "10.00", "3", "35.00"), ("Gadget", "5.00", "2", "10.00")]  # row 1: 3 x 10 != 35
    r, _ = extract(make_invoice_pdf(COLS, rows, [("Subtotal", "45.00"), ("Total payable", "45.00")]), PDF, "D")
    assert "row_arithmetic_mismatch" in codes(r)


def test_every_citation_points_at_something_real():
    r, _ = extract(make_invoice_pdf(COLS, ROWS, GOOD_SUMMARY), PDF, "DOC-9")
    assert validate_sources(r) == []
    c = r.invoice.invoice_number.source
    assert c.document_id == "DOC-9" and c.page == 1 and 0 <= c.bbox[0] < c.bbox[2] <= 1 and "AT-77" in c.text


def test_corrupt_and_encrypted_pdfs_are_permanent_errors():
    with pytest.raises(PermanentError, match="Unreadable PDF"):
        extract(b"%PDF-1.4\nSynthetic truncated invoice", PDF, "D")
    import pymupdf
    doc = pymupdf.open()
    doc.new_page().insert_text((72, 72), "secret")
    locked = doc.tobytes(encryption=pymupdf.PDF_ENCRYPT_AES_256, user_pw="x", owner_pw="y")
    with pytest.raises(PermanentError, match="password"):
        extract(locked, PDF, "D")


def test_unreadable_image_is_permanent():
    with pytest.raises(PermanentError, match="Unreadable image"):
        extract(b"\x89PNG\r\n\x1a\nnot really a png", "image/png", "D")


def test_ocr_engine_missing_is_transient(monkeypatch):
    monkeypatch.setattr(settings, "tesseract_cmd", "C:/definitely/not/tesseract.exe")
    monkeypatch.setattr(ocr.shutil, "which", lambda _: None)
    from PIL import Image
    import io
    buf = io.BytesIO()
    Image.new("RGB", (1500, 1500), "white").save(buf, "PNG")
    with pytest.raises(TransientError, match="not available"):
        extract(buf.getvalue(), "image/png", "D")


# ------------------------------------------------------------- through the API
def test_api_extraction_export_and_page_image_with_access_control(make_client, ids, drain):
    alice = make_client("alice@northwind.test")
    cid = ids["clients"]["Juniper Transit"]
    doc_id = upload(alice, cid, ("inv.pdf", make_invoice_pdf(COLS, ROWS, GOOD_SUMMARY))).json()["results"][0]["document_id"]
    assert alice.get(f"/api/documents/{doc_id}/extraction").status_code == 409  # nothing extracted yet
    drain()
    ex = alice.get(f"/api/documents/{doc_id}/extraction").json()
    assert ex["invoice"]["invoice_number"]["value"] == "AT-77" and ex["pages"][0]["words"] is None
    assert alice.get(f"/api/documents/{doc_id}/extraction?include=words").json()["pages"][0]["words"]
    dl = alice.get(f"/api/documents/{doc_id}/extraction?download=true")
    assert "attachment" in dl.headers["content-disposition"]
    box = ex["invoice"]["invoice_number"]["source"]["bbox"]
    img = alice.get(f"/api/documents/{doc_id}/pages/1/image?highlight={','.join(map(str, box))}&crop=true")
    assert img.status_code == 200 and img.headers["content-type"] == "image/png" and img.content[:4] == b"\x89PNG"
    assert alice.get(f"/api/documents/{doc_id}/pages/1/image?highlight=0.9,0.9,0.1,0.1").status_code == 422
    assert alice.get(f"/api/documents/{doc_id}/pages/9").status_code == 404
    for who in ("bob@northwind.test", "dave@harbor.test"):  # unassigned member / other firm
        c = make_client(who)
        for path in ("extraction", "pages/1", "pages/1/image"):
            assert c.get(f"/api/documents/{doc_id}/{path}").status_code == 404


def test_ocr_outage_retries_then_fails_at_extract_and_recovers_after_retry(make_client, ids, drain, monkeypatch):
    from io import BytesIO
    from PIL import Image
    buf = BytesIO()
    Image.new("RGB", (1500, 1500), "white").save(buf, "PNG")
    alice = make_client("alice@northwind.test")
    doc_id = upload(alice, ids["clients"]["Juniper Transit"], ("scan.png", buf.getvalue())).json()["results"][0]["document_id"]
    real_which, real_cmd = ocr.shutil.which, settings.tesseract_cmd
    monkeypatch.setattr(settings, "tesseract_cmd", "C:/definitely/not/tesseract.exe")
    monkeypatch.setattr(ocr.shutil, "which", lambda _: None)
    drain()
    d = alice.get(f"/api/documents/{doc_id}").json()
    assert d["status"] == "failed" and d["failed_stage"] == "extract" and "not available" in d["error"]
    assert d["jobs"][0]["attempts"] == settings.job_max_attempts  # retried with a cap, not forever
    monkeypatch.setattr(settings, "tesseract_cmd", real_cmd)  # the dependency is back
    monkeypatch.setattr(ocr.shutil, "which", real_which)
    need_ocr()
    alice.post(f"/api/documents/{doc_id}/retry")
    drain()
    assert alice.get(f"/api/documents/{doc_id}").json()["status"] == "ready"


# ------------------------------------------------------------- the demo fixtures
def test_fixture_steel_invoice_two_pages_reconciles():
    r, _ = extract(fixture_bytes("01_Juniper_Transit/01_steel_tax_invoice.pdf"), PDF, "D")
    inv = r.invoice
    assert r.pipeline["ocr_pages"] == [] and r.page_count == 2
    assert inv.vendor.value == "Northforge Steelworks" and inv.invoice_number.value == "NST-441"
    assert len(inv.line_items) == 30 and {i.page for i in inv.line_items} == {1, 2}
    assert inv.displayed_total.value == "112406.80" and inv.computed["rows_total"] == "95260.00"
    assert not [w for w in r.warnings if w.severity == "warning"]
    assert inv.parties["manufacturer"].name.value == "Northforge Steelworks"
    assert validate_sources(r) == []


def test_fixture_register_has_all_173_rows_across_pages():
    r, _ = extract(fixture_bytes("02_Meridian_Venue_Works/04_GST_sectionwise_invoice_register.pdf"), PDF, "D")
    tables = [b.table for p in r.pages for b in p.blocks if b.kind == "table"]
    assert r.doc_type == "register" and len(tables) == 7
    assert sum(len(t.rows) for t in tables) == 173 and all(len(t.header) == 12 for t in tables)


def test_fixture_agreement_keeps_clauses_and_page_numbers():
    r, _ = extract(fixture_bytes("03_Cedar_Fulfilment/02_vendor_agreement_24_pages.pdf"), PDF, "D")
    assert r.page_count == 24 and r.pipeline["ocr_pages"] == []
    assert "overrides the standard shipment deadline" in r.pages[12].text  # page 13 (1-based), not the opening pages
    assert "1.1 Applicability" in r.pages[0].text
    assert not any("\ufffd" in p.text for p in r.pages)


def test_fixture_credit_note_references_original_invoice():
    r, _ = extract(fixture_bytes("02_Meridian_Venue_Works/02_credit_note_with_original_reference.pdf"), PDF, "D")
    assert r.doc_type == "credit_note" and r.invoice.displayed_total.value == "-2102.76"
    assert any(x.label.lower() == "po / original invoice" and x.value.value == "RM-071" for x in r.invoice.references)
    assert r.invoice.parties["manufacturer"].name.value == "Arcbeam Rolling Works"


def test_fixture_scanned_invoice_png_reports_mismatch_and_flags_note():
    need_ocr()
    r, _ = extract(fixture_bytes("04_OCR_And_Recovery/03_scanned_invoice.png"), "image/png", "D")
    inv = r.invoice
    assert inv.vendor.value == "Quartz Paper Co." and inv.invoice_number.value == "QP-2026-031"
    assert [i.amount.value for i in inv.line_items] == ["2160.00", "600.00", "480.00"]
    w = next(w for w in r.warnings if w.code == "total_mismatch")
    assert w.details["displayed"] == "3250.00" and w.details["computed"] == "3240.00"
    hw = [f for f in r.flags if f.kind == "handwritten"]
    assert hw and hw[0].needs_review and hw[0].bbox[1] > 0.6  # the note is flagged with a box, not silently dropped
    assert validate_sources(r) == []


def test_fixture_timber_scan_discrepancy_and_handwritten_note():
    need_ocr()
    r, imgs = extract(fixture_bytes("01_Juniper_Transit/02_timber_handwritten_scan.pdf"), PDF, "D")
    assert r.pipeline["ocr_pages"] == [1, 2] and set(imgs) == {1, 2}
    inv = r.invoice
    assert inv.vendor.value == "Cedarline Timber Company" and inv.parties["seller"].gstin.value == "05DEMOX0205T1ZX"
    assert inv.parties["seller"].gstin_format_valid
    w = next(w for w in r.warnings if w.code == "total_mismatch")
    assert w.details["difference"] == "+75.00"
    notes = [f for f in r.flags if f.kind == "handwritten"]
    assert {f.page for f in notes} == {1, 2} and all(f.needs_review for f in notes)
    assert all(0.69 < f.bbox[1] < 0.82 for f in notes)  # boxed where the annotation sits
    low = [f for f in notes if "too low to transcribe" in f.note]
    assert low and all(f.text not in r.pages[f.page - 1].text for f in low)  # an unverified guess is NOT in the transcript
    assert validate_sources(r) == []


def test_fixture_rotated_jpeg_is_uprighted_and_matches_png():
    need_ocr()
    r, _ = extract(fixture_bytes("04_OCR_And_Recovery/timber_invoice_handwritten_rotated.jpg"), "image/jpeg", "D")
    assert any("rotated" in n for n in r.pages[0].notes)
    assert r.invoice.invoice_number.value == "CT-205" and len(r.invoice.line_items) == 16


def test_fixture_registration_scan_gstin_is_repaired_and_flagged():
    need_ocr()
    r, _ = extract(fixture_bytes("02_Meridian_Venue_Works/03_manufacturer_registration_scan.pdf"), PDF, "D")
    assert r.doc_type == "gst_registration"
    g = r.registration.gstin
    assert r.registration.name.value == "Arcbeam Rolling Works" and g.value == "05DEMOX0105A1ZX"
    assert g.needs_review and g.raw != g.value  # OCR text differs from the repaired value: audit trail kept
    assert any("identifier" in n for n in r.pages[0].notes)


def test_fixture_corrupted_pdf_is_a_permanent_failure():
    with pytest.raises(PermanentError):
        extract(fixture_bytes("04_OCR_And_Recovery/corrupted_invoice_expected_failure.pdf"), PDF, "D")


def test_api_scanned_upload_serves_the_ocr_image_with_highlighted_flag(make_client, ids, drain):
    need_ocr()
    alice = make_client("alice@northwind.test")
    cid = ids["clients"]["Juniper Transit"]
    doc_id = upload(alice, cid, ("scan.png", fixture_bytes("04_OCR_And_Recovery/03_scanned_invoice.png"))).json()["results"][0]["document_id"]
    drain()
    d = alice.get(f"/api/documents/{doc_id}").json()
    assert d["status"] == "ready" and d["pages"] == 1
    ex = alice.get(f"/api/documents/{doc_id}/extraction").json()
    assert ex["pages"][0]["method"] == "ocr" and ex["invoice"]["vendor"]["value"] == "Quartz Paper Co."
    flag = next(f for f in ex["flags"] if f["kind"] == "handwritten")
    box = ",".join(map(str, flag["bbox"]))
    full = alice.get(f"/api/documents/{doc_id}/pages/1/image")
    crop = alice.get(f"/api/documents/{doc_id}/pages/1/image?highlight={box}&crop=true")
    assert full.status_code == crop.status_code == 200
    from io import BytesIO
    from PIL import Image
    assert Image.open(BytesIO(crop.content)).size[0] < Image.open(BytesIO(full.content)).size[0]  # cropped around the note
