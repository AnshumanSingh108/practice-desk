"""File storage: content-addressed paths under STORAGE_DIR (firm/client/sha256).

With BLOB_MIRROR=true every file is ALSO written to the `blobs` table, and a missing local file is restored from it on
demand, so a host with an ephemeral disk (free tiers) loses nothing across restarts or redeploys.
"""
import io
import os
from pathlib import Path

from app.config import settings


def path_for(firm_id: str, client_id: str, sha256: str) -> Path:
    """Content-addressed and tenant-prefixed. The user-supplied filename is never part of the path."""
    return Path(settings.storage_dir) / firm_id / client_id / sha256


# ---- durable mirror ------------------------------------------------------------------------------------------
def _session_factory():
    from app.db.base import SessionLocal
    return SessionLocal


def _key(p: Path) -> str:
    return Path(p).relative_to(Path(settings.storage_dir)).as_posix()


def _mirror_put(p: Path, data: bytes) -> None:
    if not settings.blob_mirror:
        return
    from app.db.models import Blob
    with _session_factory()() as db:
        if db.get(Blob, _key(p)) is None:
            db.add(Blob(key=_key(p), data=data))
            db.commit()


def _restore(p: Path) -> Path:
    """Local file missing (fresh container)? Pull it back from the mirror."""
    if p.exists() or not settings.blob_mirror:
        return p
    from app.db.models import Blob
    with _session_factory()() as db:
        row = db.get(Blob, _key(p))
        if row is not None:
            p.parent.mkdir(parents=True, exist_ok=True)
            tmp = p.with_name(p.name + f".{os.getpid()}.tmp")
            tmp.write_bytes(row.data)
            os.replace(tmp, p)
    return p


def local_path(firm_id: str, client_id: str, sha256: str) -> Path:
    """Path to read the original from (restored from the mirror if the disk was wiped)."""
    return _restore(path_for(firm_id, client_id, sha256))


# ---- originals -------------------------------------------------------------------------------------------------
def save(firm_id: str, client_id: str, sha256: str, data: bytes) -> Path:
    p = path_for(firm_id, client_id, sha256)
    _mirror_put(p, data)
    if p.exists():
        return p
    p.parent.mkdir(parents=True, exist_ok=True)
    tmp = p.with_name(p.name + f".{os.getpid()}.tmp")
    tmp.write_bytes(data)
    os.replace(tmp, p)  # atomic: a reader never sees a half-written file
    return p


# ---- OCR page images -------------------------------------------------------------------------------------------
def page_image_path(firm_id: str, client_id: str, sha256: str, page_no: int) -> Path:
    base = path_for(firm_id, client_id, sha256)
    return _restore(base.with_name(base.name + ".pages") / f"{page_no}.jpg")


def save_page_image(firm_id: str, client_id: str, sha256: str, page_no: int, img, max_side: int = 2000) -> None:
    """The upright/deskewed image the OCR read, so stored boxes line up with what the reviewer sees."""
    base = path_for(firm_id, client_id, sha256)
    p = base.with_name(base.name + ".pages") / f"{page_no}.jpg"
    p.parent.mkdir(parents=True, exist_ok=True)
    if max(img.size) > max_side:
        k = max_side / max(img.size)
        img = img.resize((round(img.width * k), round(img.height * k)))
    buf = io.BytesIO()
    img.convert("RGB").save(buf, format="JPEG", quality=85)
    data = buf.getvalue()
    tmp = p.with_name(p.name + f".{os.getpid()}.tmp")
    tmp.write_bytes(data)
    os.replace(tmp, p)
    if settings.blob_mirror:  # a re-OCR may produce a different image: replace the mirrored copy
        from app.db.models import Blob
        with _session_factory()() as db:
            row = db.get(Blob, _key(p))
            if row is None:
                db.add(Blob(key=_key(p), data=data))
            else:
                row.data = data
            db.commit()
