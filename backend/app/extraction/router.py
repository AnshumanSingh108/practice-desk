import io
import json

import pymupdf
from fastapi import APIRouter, Depends, HTTPException, Query
from fastapi.responses import JSONResponse, Response
from PIL import Image, ImageDraw
from sqlalchemy import select
from sqlalchemy.orm import Session

from app.auth.deps import get_current_user
from app.db.base import get_db
from app.db.models import Extraction, Page, User
from app.documents import storage
from app.documents.access import load_document
from app.tenancy import guard

router = APIRouter(tags=["extraction"])


def _extraction(db: Session, user: User, document_id: str):
    doc = load_document(db, user, document_id)
    ex = db.get(Extraction, document_id)
    if ex is None:
        raise HTTPException(409, f"No extraction yet (document status: {doc.status}"
                                 f"{', failed at ' + doc.failed_stage if doc.failed_stage else ''})")
    return doc, ex


def _with_words(db: Session, document_id: str, data: dict) -> dict:
    words = {p.page_no: p.words for p in db.scalars(select(Page).where(Page.document_id == document_id))}
    for p in data["pages"]:
        p["words"] = words.get(p["page_no"])
    return data


@router.get("/documents/{document_id}/extraction")
def get_extraction(document_id: str, include: str = "", download: bool = False,
                   user: User = Depends(get_current_user), db: Session = Depends(get_db)):
    """The full result: page transcriptions (reading order), blocks/tables, structured invoice data, warnings, flags.
    ?include=words adds every word with its box. ?download=true sends it as a JSON file."""
    doc, ex = _extraction(db, user, document_id)
    data = json.loads(json.dumps(ex.data))
    if "words" in include.split(","):
        data = _with_words(db, document_id, data)
    headers = {"Content-Disposition": f'attachment; filename="extraction-{doc.id}.json"'} if download else None
    return JSONResponse(data, headers=headers)


@router.get("/documents/{document_id}/pages/{page_no}")
def get_page(document_id: str, page_no: int, include: str = "",
             user: User = Depends(get_current_user), db: Session = Depends(get_db)):
    _, ex = _extraction(db, user, document_id)
    pages = ex.data["pages"]
    if not 1 <= page_no <= len(pages):
        raise guard.not_found()
    page = dict(pages[page_no - 1])
    if "words" in include.split(","):
        page = _with_words(db, document_id, {"pages": [page]})["pages"][0]
    return page


def _parse_box(s: str | None):
    if not s:
        return None
    try:
        box = [float(x) for x in s.split(",")]
    except ValueError:
        raise HTTPException(422, "highlight must be x0,y0,x1,y1 as numbers in 0..1")
    if len(box) != 4 or not all(0 <= v <= 1 for v in box) or box[0] >= box[2] or box[1] >= box[3]:
        raise HTTPException(422, "highlight must be x0,y0,x1,y1 in 0..1 with x0<x1 and y0<y1")
    return box


@router.get("/documents/{document_id}/pages/{page_no}/image")
def page_image(document_id: str, page_no: int, highlight: str | None = None, crop: bool = False,
               width: int = Query(900, ge=200, le=2000),
               user: User = Depends(get_current_user), db: Session = Depends(get_db)):
    """The page as an image, optionally with a highlighted box (a cited field / clause) and cropped around it.
    OCR pages serve the exact upright image the OCR read, so boxes line up."""
    doc = load_document(db, user, document_id)
    page = db.get(Page, (document_id, page_no))
    if page is None:
        raise guard.not_found()
    box = _parse_box(highlight)
    if page.method == "ocr":
        p = storage.page_image_path(doc.firm_id, doc.client_id, doc.sha256, page_no)
        if not p.exists():
            raise guard.not_found()
        img = Image.open(p).convert("RGB")
    else:
        pdf = pymupdf.open(stream=storage.local_path(doc.firm_id, doc.client_id, doc.sha256).read_bytes(), filetype="pdf")
        pg = pdf[page_no - 1]
        pix = pg.get_pixmap(matrix=pymupdf.Matrix(width / pg.rect.width, width / pg.rect.width), alpha=False)
        img = Image.frombytes("RGB", (pix.width, pix.height), pix.samples)
    if img.width != width and not crop:
        img = img.resize((width, round(img.height * width / img.width)))
    if box:
        W, H = img.size
        px = [box[0] * W, box[1] * H, box[2] * W, box[3] * H]
        over = Image.new("RGBA", img.size, (0, 0, 0, 0))
        d = ImageDraw.Draw(over)
        d.rectangle(px, fill=(255, 200, 0, 70), outline=(220, 0, 0, 255), width=max(2, W // 400))
        img = Image.alpha_composite(img.convert("RGBA"), over).convert("RGB")
        if crop:
            mx, my = 0.08 * W, 0.04 * H
            img = img.crop((max(0, px[0] - mx), max(0, px[1] - my), min(W, px[2] + mx), min(H, px[3] + my)))
    buf = io.BytesIO()
    img.save(buf, "PNG")
    return Response(buf.getvalue(), media_type="image/png", headers={"Cache-Control": "private, max-age=60"})
