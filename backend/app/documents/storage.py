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
