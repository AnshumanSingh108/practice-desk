"""Text-layer path: exact words and boxes straight from the PDF, no OCR."""
import pymupdf

from app.extraction.layout import W

MIN_WORDS = 8
MIN_CHARS = 40


def page_words(page: "pymupdf.Page") -> list[W]:
    out = []
    for x0, y0, x1, y1, text, *_ in page.get_text("words"):
        if text.strip():
            out.append(W(text=text, x0=x0, y0=y0, x1=x1, y1=y1))
    return out


def has_usable_text(words: list[W]) -> bool:
    return len(words) >= MIN_WORDS and sum(len(w.text) for w in words) >= MIN_CHARS
