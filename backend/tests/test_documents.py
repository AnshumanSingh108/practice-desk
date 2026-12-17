from sqlalchemy import func, select

from app.config import settings
from app.db.models import Document, Page
from tests.conftest import make_pdf, upload

CORRUPT = b"%PDF-1.4\nSynthetic truncated invoice"


def juniper(ids):
    return ids["clients"]["Juniper Transit"]


def test_upload_acknowledges_immediately_with_stable_id(make_client, ids):
    alice = make_client("alice@northwind.test")
    r = upload(alice, juniper(ids), ("a.pdf", make_pdf("A")))
    assert r.status_code == 202
    item = r.json()["results"][0]
    assert item["status"] == "queued" and item["duplicate"] is False
    # nothing has processed yet, the id is already usable
    d = alice.get(f"/api/documents/{item['document_id']}").json()
    assert d["status"] == "queued" and d["pages"] is None


def test_status_transitions_queued_to_ready(make_client, ids, drain, Session):
    alice = make_client("alice@northwind.test")
    doc_id = upload(alice, juniper(ids), ("a.pdf", make_pdf("A"))).json()["results"][0]["document_id"]
    from app.jobs.runner import run_one
    seen = ["queued"]
    for _ in range(2):  # extract then index
        run_one(Session, "w")
        seen.append(alice.get(f"/api/documents/{doc_id}").json()["status"])
    # after extract the doc waits for its index job (queued), after index it is ready
    assert seen == ["queued", "queued", "ready"]
    d = alice.get(f"/api/documents/{doc_id}").json()
    assert d["pages"] == 1 and [j["state"] for j in d["jobs"]] == ["succeeded", "succeeded"]


def test_duplicate_bytes_same_workspace_no_duplicate_record(make_client, ids, drain, Session):
    alice = make_client("alice@northwind.test")
    data = make_pdf("same")
    first = upload(alice, juniper(ids), ("one.pdf", data)).json()["results"][0]
    drain()
    again = upload(alice, juniper(ids), ("renamed.pdf", data)).json()["results"][0]
    assert again["duplicate"] is True and again["document_id"] == first["document_id"]
    with Session() as db:
        assert db.scalar(select(func.count()).select_from(Document)) == 1
        assert db.scalar(select(func.count()).select_from(Page)) == 1


def test_same_filename_different_bytes_is_a_new_document(make_client, ids):
    alice = make_client("alice@northwind.test")
    a = upload(alice, juniper(ids), ("invoice.pdf", make_pdf("v1"))).json()["results"][0]
    b = upload(alice, juniper(ids), ("invoice.pdf", make_pdf("v2"))).json()["results"][0]
    assert a["document_id"] != b["document_id"] and b["duplicate"] is False


def test_same_bytes_in_another_workspace_is_separate(make_client, ids):
    alice = make_client("alice@northwind.test")
    data = make_pdf("shared bytes")
    a = upload(alice, ids["clients"]["Juniper Transit"], ("x.pdf", data)).json()["results"][0]
    b = upload(alice, ids["clients"]["Meridian Venue Works"], ("x.pdf", data)).json()["results"][0]
    assert a["document_id"] != b["document_id"] and b["duplicate"] is False


def test_corrupt_pdf_fails_in_extract_without_blocking_others(make_client, ids, drain):
    alice = make_client("alice@northwind.test")
    r = upload(alice, juniper(ids), ("good1.pdf", make_pdf("g1")), ("bad.pdf", CORRUPT), ("good2.pdf", make_pdf("g2")))
    by_name = {x["filename"]: x["document_id"] for x in r.json()["results"]}
    drain()
    bad = alice.get(f"/api/documents/{by_name['bad.pdf']}").json()
    assert bad["status"] == "failed" and bad["failed_stage"] == "extract"
    assert "Unreadable PDF" in bad["error"]
    assert bad["jobs"][0]["attempts"] == 1  # permanent error: no retries wasted
    for good in ("good1.pdf", "good2.pdf"):
        assert alice.get(f"/api/documents/{by_name[good]}").json()["status"] == "ready"


def test_transient_failure_retries_then_succeeds_without_duplicates(make_client, ids, drain, Session, monkeypatch):
    monkeypatch.setattr(settings, "simulate_transient_marker", "flaky")
    alice = make_client("alice@northwind.test")
    doc_id = upload(alice, juniper(ids), ("flaky.pdf", make_pdf("f", pages=3))).json()["results"][0]["document_id"]
    drain()
    d = alice.get(f"/api/documents/{doc_id}").json()
    assert d["status"] == "ready"
    assert d["jobs"][0]["attempts"] == 2  # first attempt failed transiently, second succeeded
    with Session() as db:
        assert db.scalar(select(func.count()).select_from(Page)) == 3


def test_rejects_unsupported_empty_and_oversized(make_client, ids, monkeypatch):
    alice = make_client("alice@northwind.test")
    monkeypatch.setattr(settings, "max_file_bytes", 1000)
    r = upload(alice, juniper(ids), ("note.txt", b"hello"), ("empty.pdf", b""),
               ("big.pdf", b"%PDF-" + b"0" * 2000), ("ok.pdf", b"%PDF-1.4 tiny"))
    codes = {x["filename"]: (x.get("error") or {}).get("code") for x in r.json()["results"]}
    assert codes == {"note.txt": "unsupported_type", "empty.pdf": "empty", "big.pdf": "too_large", "ok.pdf": None}
    all_bad = upload(alice, juniper(ids), ("note.txt", b"hello"))
    assert all_bad.status_code == 422


def test_type_is_sniffed_from_bytes_not_filename(make_client, ids):
    alice = make_client("alice@northwind.test")
    r = upload(alice, juniper(ids), ("sneaky.pdf", b"MZ\x90\x00 not a pdf"))
    assert r.status_code == 422


def test_workspace_pdf_cap(make_client, ids, monkeypatch):
    monkeypatch.setattr(settings, "max_pdfs_per_client", 2)
    alice = make_client("alice@northwind.test")
    r = upload(alice, juniper(ids), *[(f"{i}.pdf", make_pdf(str(i))) for i in range(3)])
    results = r.json()["results"]
    assert [x["status"] for x in results] == ["queued", "queued", "rejected"]
    assert results[2]["error"]["code"] == "workspace_limit"


def test_retry_failed_document(make_client, ids, drain):
    alice = make_client("alice@northwind.test")
    doc_id = upload(alice, juniper(ids), ("bad.pdf", CORRUPT)).json()["results"][0]["document_id"]
    drain()
    assert alice.post(f"/api/documents/{doc_id}/retry").status_code == 200
    assert alice.get(f"/api/documents/{doc_id}").json()["status"] == "queued"
    drain()  # same bytes fail again, but safely and with a fresh attempt budget
    assert alice.get(f"/api/documents/{doc_id}").json()["status"] == "failed"
    ready = upload(alice, juniper(ids), ("ok.pdf", make_pdf("ok"))).json()["results"][0]["document_id"]
    drain()
    assert alice.post(f"/api/documents/{ready}/retry").status_code == 409  # only failed docs can be retried


# --- access control on document routes -------------------------------------
def test_document_routes_enforce_client_boundary(make_client, ids):
    alice = make_client("alice@northwind.test")
    doc_id = upload(alice, juniper(ids), ("a.pdf", make_pdf("A"))).json()["results"][0]["document_id"]
    for who in ("bob@northwind.test", "dave@harbor.test"):  # unassigned same-firm / other firm
        c = make_client(who)
        assert c.get(f"/api/documents/{doc_id}").status_code == 404
        assert c.get(f"/api/clients/{juniper(ids)}/documents").status_code == 404
        assert c.post(f"/api/documents/{doc_id}/retry").status_code == 404
        assert upload(c, juniper(ids), ("x.pdf", make_pdf("X"))).status_code == 404


def test_client_user_can_upload_only_to_own_workspace(make_client, ids):
    carol = make_client("carol@juniper.test")
    assert upload(carol, juniper(ids), ("c.pdf", make_pdf("C"))).status_code == 202
    assert upload(carol, ids["clients"]["Meridian Venue Works"], ("c.pdf", make_pdf("C"))).status_code == 404


def test_blob_mirror_restores_files_after_the_disk_is_wiped(Session, monkeypatch, tmp_path):
    import shutil
    from app.config import settings
    from app.documents import storage
    monkeypatch.setattr(settings, "blob_mirror", True)
    monkeypatch.setattr(storage, "_session_factory", lambda: Session)
    from PIL import Image
    storage.save("F", "C", "abc123", b"%PDF-original-bytes")
    storage.save_page_image("F", "C", "abc123", 1, Image.new("RGB", (40, 30), "white"))
    shutil.rmtree(settings.storage_dir)  # a redeploy on an ephemeral disk
    assert storage.local_path("F", "C", "abc123").read_bytes() == b"%PDF-original-bytes"
    assert storage.page_image_path("F", "C", "abc123", 1).read_bytes()[:2] == b"\xff\xd8"
