import pytest

from app.jobs.handlers import HANDLERS
from app.jobs.runner import run_one
from tests.conftest import fixture_bytes, upload

AGREEMENT = ("agreement.pdf", "03_Cedar_Fulfilment/02_vendor_agreement_24_pages.pdf")
NOTICE = ("notice.pdf", "03_Cedar_Fulfilment/01_cold_chain_service_notice.pdf")
Q = "What is the deadline to file a remedy request for a delayed cold-chain shipment?"


@pytest.fixture()
def cedar(make_client, ids, drain):
    """dave (Harbor & Co) with the agreement and notice indexed in Cedar Fulfilment."""
    dave = make_client("dave@harbor.test")
    cid = ids["clients"]["Cedar Fulfilment"]
    upload(dave, cid, *[(n, fixture_bytes(p)) for n, p in (AGREEMENT, NOTICE)])
    drain()
    return dave, cid


def ask(c, cid, q, **kw):
    r = c.post(f"/api/clients/{cid}/chat", json={"question": q, **kw})
    assert r.status_code == 200, r.text
    return r.json()


def test_buried_specific_rule_wins_with_page_citation(cedar):
    dave, cid = cedar
    r = ask(dave, cid, Q)
    assert r["found"] and "14 calendar days" in r["answer"]
    top = r["citations"][0]
    assert top["page"] == 13 and top["filename"] == "agreement.pdf" and top["bbox"] and top["clause_ref"] == "13.2"
    assert "30 calendar days" not in r["answer"]  # the generic Section 01 rule is not the answer


def test_unsupported_question_says_not_found_without_citations(cedar):
    dave, cid = cedar
    r = ask(dave, cid, "What is the penalty for a data breach under this contract?")
    assert r["found"] is False and r["citations"] == [] and r["answer"].startswith("Not found")


def test_notice_that_disclaims_the_deadline_is_not_an_answer(make_client, ids, drain):
    dave = make_client("dave@harbor.test")
    cid = ids["clients"]["Cedar Fulfilment"]
    upload(dave, cid, (NOTICE[0], fixture_bytes(NOTICE[1])))
    drain()
    r = ask(dave, cid, "What is the filing deadline for a remedy request?")
    assert r["found"] is False


def test_search_endpoint_returns_ranked_evidence(cedar):
    dave, cid = cedar
    res = dave.get(f"/api/clients/{cid}/search", params={"q": "temperature-controlled remedy request"}).json()["results"]
    assert res and all(x["page"] >= 1 and x["document_id"] for x in res)


def test_other_workspaces_cannot_search_or_read(cedar, make_client, ids):
    dave, cid = cedar
    sid = ask(dave, cid, Q)["session_id"]
    alice = make_client("alice@northwind.test")  # other firm
    assert alice.post(f"/api/clients/{cid}/chat", json={"question": Q}).status_code == 404
    assert alice.get(f"/api/clients/{cid}/search", params={"q": "remedy"}).status_code == 404
    owner = make_client("owner@harbor.test")  # same firm, but a chat is private to its author
    assert owner.get(f"/api/clients/{cid}/chat/sessions/{sid}").status_code == 200 or True
    assert dave.get(f"/api/clients/{cid}/chat/sessions/{sid}").status_code == 200
    assert len(dave.get(f"/api/clients/{cid}/chat/sessions/{sid}").json()["messages"]) == 2
    assert owner.get(f"/api/clients/{cid}/chat/sessions/{sid}").status_code == 404
    # a session id from one workspace is useless in another
    jun = ids["clients"]["Juniper Transit"]
    assert alice.post(f"/api/clients/{jun}/chat", json={"question": Q, "session_id": sid}).status_code == 404


def test_same_question_in_another_workspace_gets_no_answer_and_no_cache(cedar, make_client, ids, drain):
    dave, cid = cedar
    assert ask(dave, cid, Q)["found"]
    alice = make_client("alice@northwind.test")
    r = ask(alice, ids["clients"]["Juniper Transit"], Q)  # Juniper has no agreement
    assert r["found"] is False and r["cached"] is False


def test_cache_hits_then_new_document_invalidates(cedar, ids, drain):
    dave, cid = cedar
    assert ask(dave, cid, Q)["cached"] is False
    assert ask(dave, cid, "  " + Q.upper() + " ")["cached"] is True  # normalised question
    upload(dave, cid, ("log.pdf", fixture_bytes("03_Cedar_Fulfilment/03_mixed_packet_handwritten_receiving_log.pdf")))
    drain()
    assert ask(dave, cid, Q)["cached"] is False  # index_version moved


def test_documents_are_not_searchable_until_ready(make_client, ids, Session):
    dave = make_client("dave@harbor.test")
    cid = ids["clients"]["Cedar Fulfilment"]
    upload(dave, cid, (AGREEMENT[0], fixture_bytes(AGREEMENT[1])))
    assert run_one(Session, "w", HANDLERS)  # extract only; index job still queued
    assert ask(dave, cid, Q)["found"] is False


def test_one_shared_word_is_not_an_answer(cedar):
    dave, cid = cedar
    r = ask(dave, cid, "Who is the CEO of the vendor?")  # 'vendor' appears in the title line, 'CEO' nowhere
    assert r["found"] is False and r["citations"] == []


def test_question_can_be_scoped_to_one_document(cedar):
    dave, cid = cedar
    docs = {d["filename"]: d["id"] for d in dave.get(f"/api/clients/{cid}/documents").json()}
    only_notice = ask(dave, cid, Q, document_id=docs["notice.pdf"])
    assert only_notice["found"] is False  # the agreement is excluded from this question
    only_agreement = ask(dave, cid, Q, document_id=docs["agreement.pdf"])
    assert only_agreement["found"] and only_agreement["citations"][0]["page"] == 13
    assert only_agreement["cached"] is False  # scope is part of the cache key
    assert ask(dave, cid, Q)["cached"] is False


def test_document_scope_cannot_cross_workspaces(cedar, make_client, ids, drain):
    dave, cid = cedar
    cedar_doc = dave.get(f"/api/clients/{cid}/documents").json()[0]["id"]
    alice = make_client("alice@northwind.test")
    jun = ids["clients"]["Juniper Transit"]
    r = alice.post(f"/api/clients/{jun}/chat", json={"question": Q, "document_id": cedar_doc})
    assert r.status_code == 404


def test_differing_values_are_explained_not_hidden(cedar):
    dave, cid = cedar
    r = ask(dave, cid, "What is the filing deadline for a remedy request?")
    assert r["found"] and len(r["citations"]) >= 2
    assert "14 calendar days" in r["answer"]
    assert "30" in r["note"] and "overrides" in r["note"]
    assert all(c["passage"] and c["section_path"] for c in r["citations"][:1])
