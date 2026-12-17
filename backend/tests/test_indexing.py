from sqlalchemy import func, select

from app.db.models import Chunk, Client, Document
from app.extraction.pipeline import extract
from app.indexing import chunker, embedder
from app.jobs.handlers import HANDLERS
from tests.conftest import fixture_bytes, upload

PDF = "application/pdf"
AGREEMENT = "03_Cedar_Fulfilment/02_vendor_agreement_24_pages.pdf"
NOTICE = "03_Cedar_Fulfilment/01_cold_chain_service_notice.pdf"


def test_buried_clause_is_its_own_chunk_with_path_and_page():
    r, _ = extract(fixture_bytes(AGREEMENT), PDF, "D")
    chunks = chunker.chunk(r)
    hit = [c for c in chunks if "14 calendar days" in c.text and "overrides" in c.text]
    assert len(hit) == 1
    c = hit[0]
    assert c.page_start == 13 and c.bbox and c.clause_ref == "13.2"
    assert "13.2" in c.section_path and "Schedule C" in c.section_path
    # the generic 30-day rule lives in a different clause, not blended into this one
    assert "30 calendar days" not in c.text


def test_page_furniture_is_not_indexed():
    r, _ = extract(fixture_bytes(AGREEMENT), PDF, "D")
    chunks = chunker.chunk(r)
    assert not any("Page 7 of 24" in c.text or "FICTIONAL QA SAMPLE" in c.text for c in chunks)
    assert all(len(c.text) <= chunker.MAX_CHARS + 200 for c in chunks if c.kind == "clause")


def test_notice_distractor_is_chunked_but_distinct():
    r, _ = extract(fixture_bytes(NOTICE), PDF, "D")
    chunks = chunker.chunk(r)
    assert any("does not change or state the filing deadline" in c.text for c in chunks)
    assert any(c.kind == "table_row" for c in chunks)


def test_invoice_gets_summary_and_row_chunks():
    r, _ = extract(fixture_bytes("01_Juniper_Transit/01_steel_tax_invoice.pdf"), PDF, "D")
    chunks = chunker.chunk(r)
    assert any(c.kind == "invoice_summary" for c in chunks)
    assert sum(c.kind == "table_row" for c in chunks) >= 30


def test_hash_embedder_is_deterministic_and_related_text_is_closer():
    a, b, c = embedder.embed_documents(["remedy request within 14 days", "remedy request deadline 14 days",
                                        "cold storage temperature log"])
    assert a == embedder.embed_documents(["remedy request within 14 days"])[0]
    dot = lambda x, y: sum(p * q for p, q in zip(x, y))  # noqa: E731
    assert dot(a, b) > dot(a, c) and len(a) == 384


def test_ready_means_searchable_and_retry_does_not_duplicate(make_client, ids, drain, Session):
    alice = make_client("alice@northwind.test")
    cid = ids["clients"]["Juniper Transit"]
    doc_id = upload(alice, cid, ("steel.pdf", fixture_bytes("01_Juniper_Transit/01_steel_tax_invoice.pdf"))
                    ).json()["results"][0]["document_id"]
    # run only the extract job: indexed content must not exist and the document must not be ready yet
    from app.jobs.runner import run_one
    assert run_one(Session, "w", HANDLERS)
    with Session() as db:
        assert db.get(Document, doc_id).status != "ready"
        assert db.scalar(select(func.count()).select_from(Chunk)) == 0
    drain()
    with Session() as db:
        n = db.scalar(select(func.count()).select_from(Chunk).where(Chunk.document_id == doc_id))
        assert db.get(Document, doc_id).status == "ready" and n > 30
        assert db.get(Client, cid).index_version == 1
        assert {c.firm_id for c in db.scalars(select(Chunk))} == {db.get(Document, doc_id).firm_id}
    # re-running the index stage rewrites, never appends
    with Session() as db:
        doc = db.get(Document, doc_id)
        HANDLERS["index"](db, doc)
        db.commit()
        assert db.scalar(select(func.count()).select_from(Chunk).where(Chunk.document_id == doc_id)) == n


def test_each_party_role_is_its_own_chunk_and_missing_gstin_is_stated():
    r, _ = extract(fixture_bytes("02_Meridian_Venue_Works/01_steel_distributor_invoice.pdf"), PDF, "D")
    parties = {c.text.split(" on ")[0]: c.text for c in chunker.chunk(r) if c.kind == "party"}
    assert any(k.startswith("Seller") for k in parties) and any(k.startswith("Manufacturer") for k in parties)
    manu = next(t for k, t in parties.items() if k.startswith("Manufacturer"))
    assert "Arcbeam" in manu
    assert all("Arcbeam" not in t for k, t in parties.items() if not k.startswith("Manufacturer"))
    assert all("GSTIN:" in t for t in parties.values())  # either a value or "not stated on the document"
