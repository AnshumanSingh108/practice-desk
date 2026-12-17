import os
from pathlib import Path

from app.config import settings


def path_for(firm_id: str, client_id: str, sha256: str) -> Path:
    """Content-addressed and tenant-prefixed. The user-supplied filename is never part of the path."""
    return Path(settings.storage_dir) / firm_id / client_id / sha256


def save(firm_id: str, client_id: str, sha256: str, data: bytes) -> Path:
    p = path_for(firm_id, client_id, sha256)
    if p.exists():
        return p
    p.parent.mkdir(parents=True, exist_ok=True)
    tmp = p.with_name(p.name + f".{os.getpid()}.tmp")
    tmp.write_bytes(data)
    os.replace(tmp, p)  # atomic: a reader never sees a half-written file
    return p


def page_image_path(firm_id: str, client_id: str, sha256: str, page_no: int) -> Path:
    base = path_for(firm_id, client_id, sha256)
    return base.with_name(base.name + ".pages") / f"{page_no}.jpg"


def save_page_image(firm_id: str, client_id: str, sha256: str, page_no: int, img, max_side: int = 2000) -> None:
    """The upright/deskewed image the OCR read, so stored boxes line up with what the reviewer sees."""
    p = page_image_path(firm_id, client_id, sha256, page_no)
    p.parent.mkdir(parents=True, exist_ok=True)
    if max(img.size) > max_side:
        k = max_side / max(img.size)
        img = img.resize((round(img.width * k), round(img.height * k)))
    tmp = p.with_name(p.name + f".{os.getpid()}.tmp")
    img.convert("RGB").save(tmp, format="JPEG", quality=85)
    os.replace(tmp, p)
