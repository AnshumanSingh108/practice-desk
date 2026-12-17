"""PDF / PNG / JPEG bytes -> ExtractionResult (+ the page images the OCR actually read).

Per page, the cheapest reliable path:
  text layer present  -> words + boxes straight from the PDF (exact, no OCR, no external call)
  otherwise           -> render / load, upright + deskew, OCR print and handwriting separately (Tesseract)
Both paths feed the same layout analysis and the same parser.
"""
import pymupdf
from PIL import Image

from app.config import settings
from app.extraction import invoice_parser, layout, ocr, pdf_text
from app.extraction.schema import ExtractionResult, Flag, PageResult
from app.extraction.validate import validate_sources
from app.jobs.errors import PermanentError


def _nb(w: float, h: float):
    return lambda b: (round(min(max(b[0] / w, 0), 1), 4), round(min(max(b[1] / h, 0), 1), 4),
                      round(min(max(b[2] / w, 0), 1), 4), round(min(max(b[3] / h, 0), 1), 4))


def _page_result(page_no: int, method: str, w: float, h: float, words: list[layout.W], flags, notes) -> PageResult:
    norm = _nb(w, h)
    blocks = layout.analyse(words, norm)
    nw = [[x.text, *norm((x.x0, x.y0, x.x1, x.y1)), x.conf, x.raw] for x in words]
    return PageResult(page_no=page_no, method=method, width=w, height=h, text=layout.page_text(blocks),
                      blocks=blocks, flags=list(flags), notes=list(notes), words=nw)


def extract(data: bytes, mime: str, document_id: str) -> tuple[ExtractionResult, dict[int, Image.Image]]:
    pages: list[PageResult] = []
    images: dict[int, Image.Image] = {}
    info: dict = {"text_pages": [], "ocr_pages": []}

    if mime == "application/pdf":
        try:
            pdf = pymupdf.open(stream=data, filetype="pdf")
            if pdf.needs_pass:
                raise PermanentError("PDF is password protected")
            n = pdf.page_count
        except PermanentError:
            raise
        except Exception as e:
            raise PermanentError(f"Unreadable PDF: {e}") from e
        if n == 0:
            raise PermanentError("PDF has no pages")
        if n > settings.max_pages:
            raise PermanentError(f"PDF has {n} pages; limit is {settings.max_pages}")
        plan = []
        for i in range(n):
            try:
                page = pdf[i]
                words = pdf_text.page_words(page) if page.rotation == 0 else []
                if pdf_text.has_usable_text(words):
                    plan.append(("text", words))
                elif not words and not page.get_images() and not page.get_drawings():
                    plan.append(("blank", []))
                else:
                    plan.append(("ocr", []))
            except Exception as e:
                raise PermanentError(f"Unreadable PDF (page {i + 1}): {e}") from e
        n_ocr = sum(1 for k, _ in plan if k == "ocr")
        if n_ocr > settings.max_ocr_pages:
            raise PermanentError(f"{n_ocr} scanned pages need OCR; limit is {settings.max_ocr_pages} per document")
        if n_ocr:
            info["tesseract"] = ocr.ensure_available()  # raises TransientError if the engine is missing
        for i, (kind, words) in enumerate(plan, start=1):
            page = pdf[i - 1]
            if kind == "text":
                pages.append(_page_result(i, "text", page.rect.width, page.rect.height, words, [], []))
                info["text_pages"].append(i)
            elif kind == "blank":
                pages.append(_page_result(i, "text", page.rect.width, page.rect.height, [],
                                          [Flag(kind="blank_page", page=i, bbox=(0, 0, 1, 1), needs_review=False,
                                                note="Page has no text and no images")], []))
                info["text_pages"].append(i)
            else:
                res = ocr.ocr_page(ocr.render_pdf_page(page), i)
                w, h = res.image.size
                pages.append(_page_result(i, "ocr", w, h, res.words, res.flags, res.notes))
                images[i] = res.image
                info["ocr_pages"].append(i)
    else:
        img = ocr.load_image(data)
        info["tesseract"] = ocr.ensure_available()
        res = ocr.ocr_page(img, 1)
        w, h = res.image.size
        pages.append(_page_result(1, "ocr", w, h, res.words, res.flags, res.notes))
        images[1] = res.image
        info["ocr_pages"].append(1)

    result = ExtractionResult(document_id=document_id, mime=mime, page_count=len(pages), pages=pages, pipeline=info)
    result.flags = [f for p in pages for f in p.flags]
    invoice_parser.parse(result)
    result.warnings += validate_sources(result)
    return result, images
