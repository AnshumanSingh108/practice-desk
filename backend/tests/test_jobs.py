from datetime import timedelta

from sqlalchemy import func, select

from app.config import settings
from app.db.models import Document, Job, Page, now
from app.jobs import queue
from app.jobs.errors import TransientError
from app.jobs.handlers import HANDLERS, extract_stage
from tests.conftest import make_pdf, upload


def test_retry_limit_is_enforced_not_infinite(make_client, ids, drain, monkeypatch):
    calls = []

    def always_fails(db, doc):
        calls.append(1)
        raise TransientError("dependency down")

    alice = make_client("alice@northwind.test")
    doc_id = upload(alice, ids["clients"]["Juniper Transit"], ("a.pdf", make_pdf("A"))).json()["results"][0]["document_id"]
    drain({**HANDLERS, "extract": always_fails})
    d = alice.get(f"/api/documents/{doc_id}").json()
    assert len(calls) == settings.job_max_attempts == 3
    assert d["status"] == "failed" and d["failed_stage"] == "extract"
    assert d["jobs"][0]["attempts"] == 3 and "dependency down" in d["jobs"][0]["last_error"]


def test_failure_in_index_stage_is_reported_as_index(make_client, ids, drain):
    def bad_index(db, doc):
        raise RuntimeError("embedding service down")

    alice = make_client("alice@northwind.test")
    doc_id = upload(alice, ids["clients"]["Juniper Transit"], ("a.pdf", make_pdf("A"))).json()["results"][0]["document_id"]
    drain({**HANDLERS, "index": bad_index})
    d = alice.get(f"/api/documents/{doc_id}").json()
    assert d["status"] == "failed" and d["failed_stage"] == "index"
    assert d["pages"] == 1  # extraction output survived the index failure
    # retry re-runs only the failed index stage, then the document becomes ready
    alice.post(f"/api/documents/{doc_id}/retry")
    drain()
    assert alice.get(f"/api/documents/{doc_id}").json()["status"] == "ready"


def test_extract_is_idempotent_after_partial_write(make_client, ids, Session):
    alice = make_client("alice@northwind.test")
    doc_id = upload(alice, ids["clients"]["Juniper Transit"], ("a.pdf", make_pdf("A", pages=4))).json()["results"][0]["document_id"]
    with Session() as db:
        doc = db.get(Document, doc_id)
        extract_stage(db, doc)
        db.commit()
        db.add(Page(document_id=doc_id, page_no=99, method="text", text="stray row from a crashed attempt"))
        db.commit()
        extract_stage(db, doc)  # the retry
        db.commit()
        assert db.scalar(select(func.count()).select_from(Page).where(Page.document_id == doc_id)) == 4


def test_stale_running_job_is_requeued_after_worker_crash(make_client, ids, Session, drain):
    alice = make_client("alice@northwind.test")
    doc_id = upload(alice, ids["clients"]["Juniper Transit"], ("a.pdf", make_pdf("A"))).json()["results"][0]["document_id"]
    with Session() as db:
        job = queue.claim_next(db, "crashed-worker")  # claimed, then the worker dies
        assert job.state == "running"
        assert queue.recover_stale(db, older_than_seconds=600) == 0  # fresh lock: left alone
        job.locked_at = now() - timedelta(seconds=3600)
        db.commit()
        assert queue.recover_stale(db, older_than_seconds=600) == 1
    drain()
    assert alice.get(f"/api/documents/{doc_id}").json()["status"] == "ready"


def test_busy_firm_cannot_starve_another_firm(make_client, ids, Session):
    a = make_client("alice@northwind.test")
    d = make_client("dave@harbor.test")
    for i in range(5):
        upload(a, ids["clients"]["Juniper Transit"], (f"{i}.pdf", make_pdf(f"a{i}")))
    upload(d, ids["clients"]["Cedar Fulfilment"], ("c.pdf", make_pdf("cedar")))
    with Session() as db:
        first_two = [queue.claim_next(db, "w1"), queue.claim_next(db, "w2")]
        firms = {j.firm_id for j in first_two}
        assert ids["firms"]["B"] in firms  # Harbor's single job is picked 2nd, not 6th
        # firm A is capped at per_firm_max_running_jobs running at once
        assert queue.claim_next(db, "w3") is not None
        assert queue.claim_next(db, "w4") is None  # A at cap (2), B has nothing left


def test_enqueue_is_idempotent(make_client, ids, Session):
    alice = make_client("alice@northwind.test")
    doc_id = upload(alice, ids["clients"]["Juniper Transit"], ("a.pdf", make_pdf("A"))).json()["results"][0]["document_id"]
    with Session() as db:
        doc = db.get(Document, doc_id)
        queue.enqueue(db, doc, "extract")
        queue.enqueue(db, doc, "extract")
        db.commit()
        assert db.scalar(select(func.count()).select_from(Job).where(Job.document_id == doc_id)) == 1
