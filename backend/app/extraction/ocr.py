"""Scan path: image -> upright, deskewed page -> words with confidence, plus a separate handwriting layer.

External step: the Tesseract OCR engine (local process, no network). Invoked ONLY for pages with no usable text
layer and for image uploads. Failures: engine missing or a call timing out raise TransientError (the job runner
retries with backoff, then fails at the extract stage); an image that cannot be decoded raises PermanentError.

Design notes
- Print and handwriting are read separately. Handwriting in these documents is blue ink: we isolate it by colour,
  paint it out of the print image (so it cannot turn into garbage words in the transcript), segment it into line /
  cell regions and OCR each region alone.
- Tesseract is poor at script handwriting. A handwritten reading is only accepted into the transcript when it is
  strict-confident; everything else is a flag (bbox + unverified candidate), never a guess. A vision model is the
  obvious upgrade for this one step (see README limitations).
"""
import io
import os
import re
import shutil

import numpy as np
import pymupdf
import pytesseract
from PIL import Image, ImageFilter, ImageOps

from app.config import settings
from app.extraction.layout import W
from app.extraction.parse_utils import gstin_candidate, is_valid_gstin
from app.extraction.schema import Flag
from app.jobs.errors import PermanentError, TransientError

Image.MAX_IMAGE_PIXELS = 60_000_000
MAX_SIDE = 4200
_WIN_DEFAULTS = (r"C:\Program Files\Tesseract-OCR\tesseract.exe", r"C:\Program Files (x86)\Tesseract-OCR\tesseract.exe")


def _configure() -> None:
    cmd = settings.tesseract_cmd or shutil.which("tesseract") or next((p for p in _WIN_DEFAULTS if os.path.exists(p)), "")
    if cmd:
        pytesseract.pytesseract.tesseract_cmd = cmd


def ensure_available() -> str:
    _configure()
    try:
        return str(pytesseract.get_tesseract_version())
    except Exception as e:
        raise TransientError(f"OCR engine (Tesseract) is not available: {e}") from e


def _data(img: Image.Image, config: str) -> dict:
    try:
        return pytesseract.image_to_data(img, config=config, output_type=pytesseract.Output.DICT,
                                         timeout=settings.ocr_timeout_seconds)
    except RuntimeError as e:  # pytesseract raises RuntimeError("Tesseract process timeout")
        raise TransientError(f"OCR timed out after {settings.ocr_timeout_seconds}s: {e}") from e
    except pytesseract.TesseractNotFoundError as e:
        raise TransientError(f"OCR engine (Tesseract) is not available: {e}") from e


# ------------------------------------------------------------------ loading
def render_pdf_page(page: "pymupdf.Page") -> Image.Image:
    zoom = settings.ocr_dpi / 72
    longest = max(page.rect.width, page.rect.height) * zoom
    if longest > MAX_SIDE:
        zoom *= MAX_SIDE / longest
    pix = page.get_pixmap(matrix=pymupdf.Matrix(zoom, zoom), alpha=False)
    return Image.frombytes("RGB", (pix.width, pix.height), pix.samples)


def load_image(data: bytes) -> Image.Image:
    try:
        im = Image.open(io.BytesIO(data))
        im.load()
        im = ImageOps.exif_transpose(im).convert("RGB")
    except (Image.DecompressionBombError, OSError, ValueError, SyntaxError) as e:
        raise PermanentError(f"Unreadable image: {e}") from e
    w, h = im.size
    if min(w, h) < 5:
        raise PermanentError("Image is too small to read")
    scale = 1.0
    if max(w, h) > MAX_SIDE:
        scale = MAX_SIDE / max(w, h)
    elif max(w, h) < 1400:  # small screenshots OCR better upscaled
        scale = 1400 / max(w, h)
    if scale != 1.0:
        im = im.resize((round(w * scale), round(h * scale)), Image.LANCZOS)
    return im


# ------------------------------------------------------------------ orientation / skew
def _good_words(img: Image.Image) -> int:
    small = img if img.width <= 1100 else img.resize((1100, round(img.height * 1100 / img.width)))
    d = _data(small, "--psm 6")
    return sum(1 for t, c in zip(d["text"], d["conf"])
               if len(t.strip()) >= 3 and sum(ch.isalpha() for ch in t) >= 3 and float(c) > 60)


def fix_orientation(img: Image.Image) -> tuple[Image.Image, int, bool]:
    """Pick the rotation (0/90/180/270) whose OCR yields the most confident words. -> (image, degrees, uncertain)"""
    s0 = _good_words(img)
    if s0 >= 25:
        return img, 0, False
    scores = {0: s0}
    for a in (90, 180, 270):
        scores[a] = _good_words(img.rotate(a, expand=True))
    best = max(scores, key=scores.get)
    if best != 0 and scores[best] >= max(15, 1.5 * s0):
        return img.rotate(best, expand=True), best, False
    return img, 0, scores[best] < 10  # nothing readable at any rotation


def deskew(img: Image.Image) -> tuple[Image.Image, float]:
    """Projection-profile skew search in [-3, 3] degrees. Returns the corrected image and the angle applied."""
    g = img.convert("L")
    small = g.resize((900, max(1, round(g.height * 900 / g.width))))
    bw = small.point(lambda v: 255 if v < 140 else 0)
    best, best_var, base = 0.0, -1.0, None
    for a in np.arange(-3.0, 3.01, 0.25):
        r = bw.rotate(float(a), resample=Image.NEAREST, fillcolor=0)
        var = float(np.var(np.asarray(r).sum(1)))
        if abs(a) < 1e-9:
            base = var
        if var > best_var:
            best, best_var = float(a), var
    if abs(best) < 0.25 or base is None or best_var < base * 1.03:
        return img, 0.0
    return img.rotate(best, resample=Image.BICUBIC, fillcolor=(255, 255, 255)), best


# ------------------------------------------------------------------ handwriting layer
def ink_mask(img: Image.Image) -> np.ndarray:
    a = np.asarray(img).astype(np.int16)
    r, g, b = a[..., 0], a[..., 1], a[..., 2]
    return (b > r + 50) & (b > g + 20) & (a.max(2) > 120)


def loose_ink_mask(img: Image.Image) -> np.ndarray:
    """Anything blue-tinted, including faint grid lines and anti-aliased pen edges. Black print is neutral, so it is
    never in here. Only ever applied inside the handwriting area."""
    a = np.asarray(img).astype(np.int16)
    return (a[..., 2] > a[..., 0] + 20) & (a[..., 2] > a[..., 1] + 8) & (a[..., 2] > 90)


def _runs(vec: np.ndarray, gap: int, minlen: int) -> list[tuple[int, int]]:
    idx = np.nonzero(vec)[0]
    if len(idx) == 0:
        return []
    out, s, p = [], idx[0], idx[0]
    for i in idx[1:]:
        if i - p > gap:
            out.append((s, p))
            s = i
        p = i
    out.append((s, p))
    return [(int(a), int(b)) for a, b in out if b - a + 1 >= minlen]


def ink_regions(mask: np.ndarray) -> list[tuple[int, int, int, int]]:
    """Row bands by horizontal projection, then column groups inside each band (cells / separate notes)."""
    s = max(1.0, mask.shape[0] / 3508)
    out = []
    for y0, y1 in _runs(mask.sum(1) > 2, gap=int(6 * s), minlen=int(12 * s)):
        h = y1 - y0 + 1
        band = mask[y0:y1 + 1]
        for x0, x1 in _runs(band.sum(0) > 0, gap=max(int(40 * s), int(h * 1.6)), minlen=int(12 * s)):
            out.append((x0, y0, x1 + 1, y1 + 1))
    return out


def read_ink_region(ink_img: Image.Image, box: tuple[int, int, int, int]):
    """OCR one handwriting region alone. -> (text, mean_conf, min_conf, n_words) or None when nothing was read."""
    x0, y0, x1, y1 = box
    pad = 14
    crop = ink_img.crop((max(0, x0 - pad), max(0, y0 - pad), x1 + pad, y1 + pad))
    best = None
    for thick in (False, True):  # thin pen strokes often read better after a slight thickening
        c = crop.filter(ImageFilter.MinFilter(3)) if thick else crop
        d = _data(c, "--psm 7")
        words = [(t.strip(), float(cf)) for t, cf in zip(d["text"], d["conf"]) if t.strip() and float(cf) >= 0]
        if not words:
            continue
        mean = sum(c for _, c in words) / len(words)
        if best is None or mean > best[1]:
            best = (" ".join(t for t, _ in words), mean, min(c for _, c in words), len(words))
    return best


_CLEAN_TOKEN = re.compile(r"[A-Za-z]{2,}[.,;:!?]?|[aAI]|\d+(?:[.:]\d+)?|[-\u2013/&]")


def _accept_handwriting(r) -> bool:
    """Strict: handwriting enters the transcript only when Tesseract is confident AND every token is word-shaped.
    (Confidence alone is not enough: it can be confidently wrong on script, e.g. '(sunt agai n'.)"""
    text, mean, low, _ = r
    tokens = text.split()
    return (sum(ch.isalpha() for ch in text) >= 5 and mean >= 70 and low >= 60
            and all(_CLEAN_TOKEN.fullmatch(t) for t in tokens)
            and any(sum(ch.isalpha() for ch in t) >= 4 for t in tokens))


# ------------------------------------------------------------------ the page
_ID_CHARS = "0123456789ABCDEFGHIJKLMNOPQRSTUVWXYZ"


def reread_identifiers(img: Image.Image, words: list[W], notes: list[str]) -> None:
    """GSTIN-like tokens decide who a bill belongs to, and plain OCR confuses O/0, S/5, X/% in them.
    Re-read just that token (padded, upscaled, digits+capitals alphabet). A result is used only if it is a 15-char
    token that passes the strict GSTIN structure, directly or after position-aware O->0 / S->5 style repair.
    The original text stays in `W.raw` and the change is logged, so it is auditable and the parser flags it for review."""
    for w in words:
        t = w.text
        if w.ink or not (13 <= len(t) <= 17) or is_valid_gstin(t):
            continue
        if sum(ch.isdigit() for ch in t) < 4 or sum(ch.isalpha() for ch in t) < 3 \
                or not all(ch.isalnum() or ch == "%" for ch in t):
            continue
        if len(t) == 15:  # smallest edit first: repair the token as read, before trusting a second read
            fixed = gstin_candidate(t)
            if fixed:
                notes.append(f"identifier repaired by GSTIN structure: {t!r} -> {fixed!r}")
                w.raw, w.text = t, fixed
                continue
        pad = 14
        crop = img.crop((max(0, w.x0 - pad), max(0, w.y0 - pad), w.x1 + pad, w.y1 + pad))
        for scale, psm in ((3, 8), (3, 13), (2, 8), (4, 8)):
            big = crop.resize((crop.width * scale, crop.height * scale), Image.LANCZOS)
            d = _data(big, f"--psm {psm} -c tessedit_char_whitelist={_ID_CHARS}")
            toks = [(x.strip(), float(c)) for x, c in zip(d["text"], d["conf"]) if x.strip() and float(c) >= 0]
            if len(toks) != 1 or len(toks[0][0]) != 15:
                continue
            new = toks[0][0]
            fixed = new if is_valid_gstin(new) else gstin_candidate(new)
            if fixed:
                notes.append(f"identifier re-read: {t!r} -> {new!r}" + (f" -> {fixed!r} (structure repair)" if fixed != new else ""))
                w.raw, w.text = t, fixed
                break


def _tokens(d: dict) -> list[W]:
    out = []
    for i, t in enumerate(d["text"]):
        t = t.replace("\ufffd", "").strip()
        conf = float(d["conf"][i])
        if t and conf >= 0:
            out.append(W(t, d["left"][i], d["top"][i], d["left"][i] + d["width"][i], d["top"][i] + d["height"][i], conf))
    return out


def _overlap(a: W, b: W) -> float:
    """Intersection area / the smaller box's area."""
    iw = min(a.x1, b.x1) - max(a.x0, b.x0)
    ih = min(a.y1, b.y1) - max(a.y0, b.y0)
    if iw <= 0 or ih <= 0:
        return 0.0
    return iw * ih / max(1.0, min((a.x1 - a.x0) * (a.y1 - a.y0), (b.x1 - b.x0) * (b.y1 - b.y0)))


def _plausible(t: str) -> bool:
    return bool(re.fullmatch(r"[\d,.\-/%:()#]+", t) or re.fullmatch(r"[A-Za-z]{3,}[,.:;]?", t)
                or re.fullmatch(r"[A-Za-z0-9]+(?:[-/][A-Za-z0-9]+)+", t))


class OcrPage:
    def __init__(self, image, words, flags, notes):
        self.image: Image.Image = image
        self.words: list[W] = words
        self.flags: list[Flag] = flags
        self.notes: list[str] = notes


def ocr_page(img: Image.Image, page_no: int) -> OcrPage:
    notes: list[str] = []
    flags: list[Flag] = []
    img, rot, uncertain = fix_orientation(img)
    if rot:
        notes.append(f"rotated {rot} degrees to upright")
    img, skew = deskew(img)
    if skew:
        notes.append(f"deskewed {skew:+.2f} degrees")
    Wd, Ht = img.size
    nb = lambda b: (round(max(0, b[0]) / Wd, 4), round(max(0, b[1]) / Ht, 4),
                    round(min(Wd, b[2]) / Wd, 4), round(min(Ht, b[3]) / Ht, 4))
    if uncertain:
        flags.append(Flag(kind="orientation_uncertain", page=page_no, bbox=(0, 0, 1, 1),
                          note="No rotation produced confident text; page orientation could not be verified"))

    mask = ink_mask(img)
    has_ink = int(mask.sum()) > 200
    regions = ink_regions(mask) if has_ink else []
    print_img = img
    if has_ink:  # paint the ink (and, inside the handwriting area, grid lines / pen fringes) out of the print image
        remove = np.asarray(Image.fromarray((mask * 255).astype(np.uint8)).filter(ImageFilter.MaxFilter(5))) > 0
        if regions:
            pad = 30
            x0 = max(0, min(r[0] for r in regions) - pad)
            y0 = max(0, min(r[1] for r in regions) - pad)
            x1 = min(Wd, max(r[2] for r in regions) + pad)
            y1 = min(Ht, max(r[3] for r in regions) + pad)
            area = np.zeros_like(remove)
            area[y0:y1, x0:x1] = True
            remove |= loose_ink_mask(img) & area
        print_img = img.copy()
        print_img.paste((255, 255, 255), mask=Image.fromarray((remove * 255).astype(np.uint8)))

    primary = _tokens(_data(print_img, f"--psm {settings.ocr_psm}"))
    if settings.ocr_supplement_psm and settings.ocr_supplement_psm != settings.ocr_psm:
        extra = _tokens(_data(print_img, f"--psm {settings.ocr_supplement_psm}"))
        primary += [t for t in extra if not any(_overlap(t, p) > 0.3 for p in primary)]
    primary.sort(key=lambda w: (w.cy, w.x0))
    reread_identifiers(print_img, primary, notes)  # before the noise filter: a GSTIN can have very low raw confidence
    words: list[W] = []
    low_run: list[W] = []

    def close_run():
        if low_run:
            box = (min(w.x0 for w in low_run), min(w.y0 for w in low_run), max(w.x1 for w in low_run), max(w.y1 for w in low_run))
            txt = " ".join(w.text for w in low_run)
            flags.append(Flag(kind="low_confidence_ocr", page=page_no, bbox=nb(box), text=txt,
                              confidence=round(sum(w.conf for w in low_run) / len(low_run), 1),
                              note="OCR confidence below threshold; verify against the image"))
            low_run.clear()

    for w in primary:
        t, conf = w.text, w.conf
        if conf < 20 and w.raw is None and not _plausible(t):  # noise: keep it out of the transcript, but say it was there
            flags.append(Flag(kind="low_confidence_ocr", page=page_no, bbox=nb((w.x0, w.y0, w.x1, w.y1)), text=t,
                              confidence=conf, note="Unreadable fragment omitted from the transcription"))
            continue
        words.append(w)
        if conf < settings.ocr_low_conf and sum(ch.isalnum() for ch in t) >= 2:
            if low_run and abs(low_run[-1].cy - w.cy) > 0.6 * w.h:
                close_run()
            low_run.append(w)
        else:
            close_run()
    close_run()

    if has_ink:
        ink_img = Image.fromarray(np.where(mask, 0, 255).astype(np.uint8))
        for box in regions:
            r = read_ink_region(ink_img, box)
            if r is not None and _accept_handwriting(r):
                words.append(W(r[0], *box, conf=round(r[1], 1), ink=True))
                flags.append(Flag(kind="handwritten", page=page_no, bbox=nb(box), text=r[0], confidence=round(r[1], 1),
                                  note="Handwritten; read by OCR with high confidence. Verify before relying on it"))
            elif r is not None and r[1] >= 15:
                flags.append(Flag(kind="handwritten", page=page_no, bbox=nb(box), text=r[0], confidence=round(r[1], 1),
                                  note="Handwritten; OCR confidence too low to transcribe. 'text' is an unverified guess, "
                                       "not part of the transcription"))
            else:
                flags.append(Flag(kind="illegible", page=page_no, bbox=nb(box), text=None,
                                  note="Handwritten or non-text marking that OCR could not read"))
    return OcrPage(img, words, flags, notes)
