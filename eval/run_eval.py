"""Repeatable evaluation of the whole system on the demo documents.

    cd backend && ./.venv/Scripts/python.exe ../eval/run_eval.py          # real embedding model
    ... run_eval.py --backend hash                                         # offline, no model download
    ... run_eval.py --only tenant_isolation                                # a single check

It runs the real API in-process (FastAPI TestClient) against a throw-away SQLite database and storage folder, so it
never touches a deployed database. It uploads every fixture through the public upload endpoint, lets the real
worker process the jobs (text layer, OCR, indexing), then asks the checks below. Writes eval/results.json and
eval/results.md and exits non-zero if any check fails.
"""
import argparse
import json
import os
import sys
import tempfile
import time
import traceback
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
FIX = ROOT / "fixtures"
TMP = Path(tempfile.mkdtemp(prefix="pd_eval_"))
os.environ["DATABASE_URL"] = f"sqlite:///{(TMP / 'eval.db').as_posix()}"  # BEFORE importing the app
sys.path.insert(0, str(ROOT / "backend"))

ap = argparse.ArgumentParser()
ap.add_argument("--backend", default="fastembed", choices=["fastembed", "hash"])
ap.add_argument("--only", default="")
args = ap.parse_args()

from fastapi.testclient import TestClient  # noqa: E402
from sqlalchemy import create_engine  # noqa: E402
from sqlalchemy.orm import sessionmaker  # noqa: E402
from sqlalchemy.pool import StaticPool  # noqa: E402

from app.auth import security  # noqa: E402
from app.config import settings  # noqa: E402
from app.db import models  # noqa: E402,F401
from app.db.base import Base, get_db  # noqa: E402
from app.extraction.schema import ExtractionResult  # noqa: E402
from app.extraction.validate import validate_sources  # noqa: E402
from app.jobs.handlers import HANDLERS  # noqa: E402
from app.jobs.runner import run_one  # noqa: E402
from app.main import app  # noqa: E402
from app.seed import DEMO_PASSWORD, seed  # noqa: E402

security.BCRYPT_ROUNDS = 4
settings.storage_dir = str(TMP / "storage")
settings.job_backoff_seconds = 0.0
settings.simulate_transient_marker = ""
settings.embedding_backend = args.backend

engine = create_engine("sqlite://", connect_args={"check_same_thread": False}, poolclass=StaticPool)
Base.metadata.create_all(engine)
Session = sessionmaker(bind=engine, expire_on_commit=False)
with Session() as _db:
    WORLD = seed(_db)


def _db():
    with Session() as db:
        yield db


app.dependency_overrides[get_db] = _db
CID = dict(WORLD["clients"])


def login(email=None):
    c = TestClient(app)
    if email:
        assert c.post("/api/auth/login", json={"email": email, "password": DEMO_PASSWORD}).status_code == 200
    return c


def upload(c, client_id, rel):
    p = FIX / rel
    r = c.post(f"/api/clients/{client_id}/documents", files=[("files", (p.name, p.read_bytes(), "application/octet-stream"))])
    return r.json()["results"][0]


def drain():
    n = 0
    while run_one(Session, "eval-worker", HANDLERS):
        n += 1
    return n


def docs(c, client_id):
    return {d["filename"]: d for d in c.get(f"/api/clients/{client_id}/documents").json()}


def extraction(c, client_id, filename):
    d = docs(c, client_id)[filename]
    return d, c.get(f"/api/documents/{d['id']}/extraction").json()


def ask(c, client_id, q, **kw):
    r = c.post(f"/api/clients/{client_id}/chat", json={"question": q, **kw})
    assert r.status_code == 200, r.text
    return r.json()


def warn_codes(ex):
    return [w["code"] for w in ex["warnings"]]


# ----------------------------------------------------------------------------------------------- corpus
CHECKS = []


def check(cid, title):
    def deco(fn):
        CHECKS.append((cid, title, fn))
        return fn
    return deco


Q_COLD = "What is the deadline to file a remedy request for a delayed cold-chain shipment?"
Q_STD = "How many days do I have to file a remedy for a standard shipment?"

ALICE = login("alice@northwind.test")
OWNER_A = login("owner@northwind.test")
DAVE = login("dave@harbor.test")


def build_corpus():
    """Everything goes in through the public API, exactly like a user's upload."""
    for rel in sorted((FIX / "01_Juniper_Transit").iterdir()):
        upload(ALICE, CID["Juniper Transit"], f"01_Juniper_Transit/{rel.name}")
    for rel in sorted((FIX / "02_Meridian_Venue_Works").iterdir()):
        upload(ALICE, CID["Meridian Venue Works"], f"02_Meridian_Venue_Works/{rel.name}")
    for rel in sorted((FIX / "03_Cedar_Fulfilment").iterdir()):
        upload(DAVE, CID["Cedar Fulfilment"], f"03_Cedar_Fulfilment/{rel.name}")
    # two extra workspaces created by the firm owner: recovery documents, and a notice with no agreement
    for name in ("Recovery Lab", "Notice Only"):
        r = OWNER_A.post(f"/api/firms/{_firm_a()}/clients", json={"name": name})
        assert r.status_code == 201, r.text
        CID[name] = r.json()["id"]
    for rel in sorted((FIX / "04_OCR_And_Recovery").iterdir()):
        upload(OWNER_A, CID["Recovery Lab"], f"04_OCR_And_Recovery/{rel.name}")
    upload(OWNER_A, CID["Notice Only"], "03_Cedar_Fulfilment/01_cold_chain_service_notice.pdf")


def _firm_a():
    return OWNER_A.get("/api/auth/me").json()["firms"][0]["firm_id"]


# ----------------------------------------------------------------------------------------------- checks
@check("buried_clause", "A rule buried on page 13 of a 24-page agreement is found and cited")
def _():
    r = ask(DAVE, CID["Cedar Fulfilment"], Q_COLD)
    top = r["citations"][0] if r["citations"] else {}
    ok = r["found"] and "14 calendar days" in r["answer"] and top.get("page") == 13 and top.get("bbox")
    return ok, f"answer={r['answer'][:110]!r} cite={top.get('filename')} p.{top.get('page')} clause={top.get('clause_ref')}"


@check("specific_beats_generic", "The same agreement's generic 30-day rule answers a standard-shipment question, not the 14-day one")
def _():
    r = ask(DAVE, CID["Cedar Fulfilment"], Q_STD)
    top = r["citations"][0] if r["citations"] else {}
    ok = r["found"] and "30 calendar days" in r["answer"] and "14 calendar days" not in r["answer"] and top.get("page") == 1
    return ok, f"answer={r['answer'][:110]!r} cite p.{top.get('page')}"


@check("distractor_not_an_answer", "A notice that explicitly does not state the deadline is not treated as the answer")
def _():
    r = ask(OWNER_A, CID["Notice Only"], "What is the filing deadline for a remedy request?")
    return (not r["found"] and not r["citations"]), f"found={r['found']} answer={r['answer'][:80]!r}"


@check("honest_not_found", "Questions the documents cannot answer return 'Not found' with no citations")
def _():
    qs = ["What is the penalty for a data breach?", "Who is the CEO of the vendor?",
          "What temperature must frozen goods be kept at?", "What is the governing law?"]
    got = {q: ask(DAVE, CID["Cedar Fulfilment"], q) for q in qs}
    bad = {q: r["answer"][:120] + " @ " + str([(c["filename"], c["page"]) for c in r["citations"]]) for q, r in got.items() if r["found"] or r["citations"]}
    return not bad, "all 4 unanswerable questions refused" if not bad else f"answered: {bad}"


@check("tenant_isolation", "Other firms, unassigned accountants and anonymous callers cannot reach a workspace by any route")
def _():
    cedar, jun = CID["Cedar Fulfilment"], CID["Juniper Transit"]
    cedar_doc = docs(DAVE, cedar)["02_vendor_agreement_24_pages.pdf"]["id"]
    jun_doc = docs(ALICE, jun)["01_steel_tax_invoice.pdf"]["id"]
    sid = ask(DAVE, cedar, Q_COLD)["session_id"]
    bob, carol, anon = login("bob@northwind.test"), login("carol@juniper.test"), login()
    meridian = CID["Meridian Venue Works"]

    def routes(client_id, doc_id):
        return [("GET", f"/api/clients/{client_id}/documents"), ("GET", f"/api/documents/{doc_id}"),
                ("GET", f"/api/documents/{doc_id}/extraction"), ("GET", f"/api/documents/{doc_id}/pages/1/image"),
                ("GET", f"/api/clients/{client_id}/search?q=remedy"), ("POST", f"/api/clients/{client_id}/chat")]

    def status(c, m, url):
        return (c.get(url) if m == "GET" else c.post(url, json={"question": Q_COLD})).status_code

    failures = []
    for who, c, cid_, did in (("alice->Cedar", ALICE, cedar, cedar_doc), ("dave->Juniper", DAVE, jun, jun_doc),
                              ("bob(unassigned)->Juniper", bob, jun, jun_doc)):
        for m, url in routes(cid_, did):
            if status(c, m, url) != 404:
                failures.append(f"{who} {m} {url.split('/api')[1]}")
    for m, url in routes(cedar, cedar_doc):
        if status(anon, m, url) != 401:
            failures.append(f"anonymous {m} {url.split('/api')[1]}")
    if carol.get(f"/api/clients/{meridian}/documents").status_code != 404:
        failures.append("client_user carol -> Meridian (not assigned)")
    if carol.get(f"/api/clients/{jun}/documents").status_code != 200:
        failures.append("client_user carol lost access to her own Juniper")
    if login("owner@harbor.test").get(f"/api/clients/{cedar}/chat/sessions/{sid}").status_code != 404:
        failures.append("firm owner could read another member's chat")
    if alice_post := ALICE.post(f"/api/clients/{jun}/chat", json={"question": Q_COLD, "session_id": sid}).status_code != 404:
        failures.append(f"chat session id reused in another workspace -> {alice_post}")
    return not failures, "no route leaked (30+ requests)" if not failures else f"LEAKS: {failures}"


@check("no_cross_client_answers", "The same question in a workspace without the agreement is not answered and not served from cache")
def _():
    ask(DAVE, CID["Cedar Fulfilment"], Q_COLD)  # warms Cedar's cache
    r = ask(ALICE, CID["Juniper Transit"], Q_COLD)
    cedar_ids = {d["id"] for d in docs(DAVE, CID["Cedar Fulfilment"]).values()}
    leaked = [c for c in r["citations"] if c["document_id"] in cedar_ids]
    return (not r["found"] and not r["cached"] and not leaked), f"found={r['found']} cached={r['cached']} cedar_citations={len(leaked)}"


@check("reconciliation", "Totals are checked, not trusted: a mismatch is reported (never silently fixed) and a clean invoice stays clean")
def _():
    rows = []
    _, steel = extraction(ALICE, CID["Juniper Transit"], "01_steel_tax_invoice.pdf")
    clean = not [w for w in steel["warnings"] if w["severity"] == "warning"] and steel["invoice"]["displayed_total"]["value"] == "112406.80" and len(steel["invoice"]["line_items"]) == 30
    rows.append(f"steel: total {steel['invoice']['displayed_total']['value']}, {len(steel['invoice']['line_items'])} rows, warnings={warn_codes(steel)}")
    _, timber = extraction(ALICE, CID["Juniper Transit"], "02_timber_handwritten_scan.pdf")
    t_ok = "total_mismatch" in warn_codes(timber)
    rows.append(f"timber scan: {warn_codes(timber)}")
    _, scan = extraction(OWNER_A, CID["Recovery Lab"], "03_scanned_invoice.png")
    s_ok = "total_mismatch" in warn_codes(scan)
    rows.append(f"scanned png: {warn_codes(scan)}")
    mism = next(w for w in timber["warnings"] if w["code"] == "total_mismatch")
    shown = timber["invoice"]["displayed_total"]["value"]
    keeps = shown is not None and mism["details"] and True  # displayed value kept, difference reported
    return clean and t_ok and s_ok and keeps, "; ".join(rows)


@check("credit_note_and_references", "A credit note keeps its negative total and its link to the original invoice")
def _():
    _, ex = extraction(ALICE, CID["Meridian Venue Works"], "02_credit_note_with_original_reference.pdf")
    inv = ex["invoice"]
    refs = " ".join(f"{r['label']} {r['value']['value']}" for r in inv["references"])
    ok = inv["doc_type"] == "credit_note" and inv["displayed_total"]["value"] == "-2102.76" and "RM-071" in refs
    return ok, f"type={inv['doc_type']} total={inv['displayed_total']['value']} refs={refs[:90]!r}"


@check("multi_page_register", "A 7-page, 12-column GST register yields every row (173) with no page dropped")
def _():
    _, ex = extraction(ALICE, CID["Meridian Venue Works"], "04_GST_sectionwise_invoice_register.pdf")
    per_page = [sum(len(b["table"]["rows"]) for b in p["blocks"] if b["kind"] == "table") for p in ex["pages"]]
    cols = {len(b["table"]["header"]) for p in ex["pages"] for b in p["blocks"] if b["kind"] == "table"}
    return (sum(per_page) == 173 and len(per_page) == 7 and cols == {12}), f"rows per page={per_page} columns={sorted(cols)}"


@check("citations_verifiable", "Every cited value points at a real page, a valid box, and text that is actually on that page")
def _():
    total, bad = 0, []
    for c, cid_ in ((ALICE, CID["Juniper Transit"]), (ALICE, CID["Meridian Venue Works"]), (DAVE, CID["Cedar Fulfilment"]),
                    (OWNER_A, CID["Recovery Lab"])):
        for name, d in docs(c, cid_).items():
            if d["status"] != "ready":
                continue
            ex = c.get(f"/api/documents/{d['id']}/extraction").json()
            problems = validate_sources(ExtractionResult.model_validate(ex))
            total += 1
            bad += [f"{name}: {p.message}" for p in problems]
    return (total >= 10 and not bad), f"{total} documents checked, {len(bad)} bad citations {bad[:2]}"


@check("ocr_and_recovery", "Rotated/scanned images are read; handwriting is flagged, never invented; a mangled ID is repaired but marked for review")
def _():
    out = []
    d, rot = extraction(OWNER_A, CID["Recovery Lab"], "timber_invoice_handwritten_rotated.jpg")
    rot_ok = d["status"] == "ready" and len(rot["invoice"]["line_items"]) == 16
    out.append(f"rotated jpg: {d['status']}, {len(rot['invoice']['line_items'])} rows")
    _, reg = extraction(ALICE, CID["Meridian Venue Works"], "03_manufacturer_registration_scan.pdf")
    g = reg["registration"]["gstin"]
    reg_ok = g["value"] == "05DEMOX0105A1ZX" and g["needs_review"] and g["raw"] != g["value"]
    out.append(f"registration GSTIN {g['value']} (page showed {g['raw']!r}, review={g['needs_review']})")
    _, tim = extraction(ALICE, CID["Juniper Transit"], "02_timber_handwritten_scan.pdf")
    hw = [f for f in tim["flags"] if f["kind"] == "handwritten"]
    transcript = " ".join(p["text"] for p in tim["pages"])
    hw_ok = bool(hw) and all(f["needs_review"] and f["bbox"] and not (f["text"] and f["text"] in transcript) for f in hw)
    out.append(f"timber handwriting: {len(hw)} flag(s) with box, guess kept out of transcript")
    return rot_ok and reg_ok and hw_ok, "; ".join(out)


@check("duplicates_and_failures", "Duplicates collapse to one document; a corrupted file fails visibly at the right stage with bounded retries")
def _():
    jun = CID["Juniper Transit"]
    before = docs(ALICE, jun)
    again = upload(ALICE, jun, "01_Juniper_Transit/01_steel_tax_invoice.pdf")
    dup_ok = again["duplicate"] and again["document_id"] == before["01_steel_tax_invoice.pdf"]["id"] and len(docs(ALICE, jun)) == len(before)
    d = docs(OWNER_A, CID["Recovery Lab"])["corrupted_invoice_expected_failure.pdf"]
    detail = OWNER_A.get(f"/api/documents/{d['id']}").json()
    fail_ok = d["status"] == "failed" and d["failed_stage"] == "extract" and detail["jobs"][0]["attempts"] <= settings.job_max_attempts and bool(d["error"])
    hits = OWNER_A.get(f"/api/clients/{CID['Recovery Lab']}/search?q=invoice").json()["results"]
    unsearchable = all(h["document_id"] != d["id"] for h in hits)
    return dup_ok and fail_ok and unsearchable, f"duplicate->same id={dup_ok}; corrupted: {d['status']} at {d['failed_stage']} after {detail['jobs'][0]['attempts']} attempt(s), not searchable={unsearchable}"


@check("cache_is_scoped_and_invalidated", "Repeat questions hit the cache; a newly indexed document invalidates it")
def _():
    cedar = CID["Cedar Fulfilment"]
    ask(DAVE, cedar, Q_STD)
    hit = ask(DAVE, cedar, "  " + Q_STD.upper())["cached"]
    up = upload(DAVE, cedar, "04_OCR_And_Recovery/01_text_invoice.pdf")
    drain()
    after = ask(DAVE, cedar, Q_STD)["cached"]
    return (hit and not after), f"repeat cached={hit}; after indexing a new document cached={after}"


@check("steel_question_per_workspace", "The same steel question in two client workspaces gives different, correctly cited answers")
def _():
    q = "What is the total amount on the steel invoice?"
    a, b = ask(ALICE, CID["Juniper Transit"], q), ask(ALICE, CID["Meridian Venue Works"], q)
    own_a = {d["id"] for d in docs(ALICE, CID["Juniper Transit"]).values()}
    own_b = {d["id"] for d in docs(ALICE, CID["Meridian Venue Works"]).values()}
    ok = (a["found"] and b["found"] and a["answer"] != b["answer"]
          and all(c["document_id"] in own_a for c in a["citations"]) and all(c["document_id"] in own_b for c in b["citations"]))
    return ok, f"Juniper: {a['answer'][:90]!r} | Meridian: {b['answer'][:90]!r}"


@check("parties_kept_separate", "Seller, bill-to and manufacturer are answered separately; an unestablished relationship is not inferred")
def _():
    m = CID["Meridian Venue Works"]
    seller = ask(ALICE, m, "Who is the seller on the distributor invoice?")
    maker = ask(ALICE, m, "Who is the manufacturer on the distributor invoice?")
    bill = ask(ALICE, m, "Who is the bill-to party on the distributor invoice?")
    unknown = ask(ALICE, m, "What is the GSTIN of the freight carrier?")
    ok = ("Rivetlane" in seller["answer"] and "Arcbeam" in maker["answer"] and "Arcbeam" not in seller["answer"]
          and bill["found"] and not unknown["found"])
    return ok, f"seller={seller['answer'][:60]!r} manufacturer={maker['answer'][:60]!r} bill_to={bill['answer'][:60]!r} carrier_gstin found={unknown['found']}"


@check("document_scope_and_conflict", "A question can target one document; passages that differ are shown with an explanation")
def _():
    cedar = CID["Cedar Fulfilment"]
    ds = docs(DAVE, cedar)
    only_notice = ask(DAVE, cedar, Q_COLD, document_id=ds["01_cold_chain_service_notice.pdf"]["id"])
    r = ask(DAVE, cedar, "What is the filing deadline for a remedy request?")
    ok = (not only_notice["found"]) and r["found"] and len(r["citations"]) >= 2 and "overrides" in r.get("note", "")
    return ok, f"notice-only found={only_notice['found']}; note={r.get('note', '')[:140]!r}"


# ----------------------------------------------------------------------------------------------- run
def main():
    t0 = time.time()
    print(f"embedding backend: {args.backend}   workdir: {TMP}")
    build_corpus()
    n = drain()
    print(f"ingested fixtures: {n} jobs in {time.time() - t0:.0f}s")
    results = []
    for cid, title, fn in CHECKS:
        if args.only and args.only != cid:
            continue
        t = time.time()
        try:
            ok, evidence = fn()
        except Exception as e:  # a crashing check is a failing check
            ok, evidence = False, f"EXCEPTION {type(e).__name__}: {e}\n{traceback.format_exc(limit=3)}"
        results.append({"id": cid, "title": title, "passed": bool(ok), "evidence": evidence, "seconds": round(time.time() - t, 1)})
        print(f"[{'PASS' if ok else 'FAIL'}] {cid}: {evidence}")
    passed = sum(r["passed"] for r in results)
    summary = {"backend": args.backend, "passed": passed, "total": len(results), "checks": results}
    out = ROOT / "eval"
    (out / "results.json").write_text(json.dumps(summary, indent=2), encoding="utf-8")
    lines = [f"# Evaluation results ({args.backend} embeddings)", "", f"**{passed}/{len(results)} checks passed**", "",
             "| Check | Result | Evidence |", "|---|---|---|"]
    for r in results:
        lines.append(f"| {r['id']} — {r['title']} | {'PASS' if r['passed'] else 'FAIL'} | {r['evidence'].splitlines()[0][:220].replace('|', '/')} |")
    (out / "results.md").write_text("\n".join(lines) + "\n", encoding="utf-8")
    print(f"\n{passed}/{len(results)} passed")
    sys.exit(0 if passed == len(results) else 1)


if __name__ == "__main__":
    main()
