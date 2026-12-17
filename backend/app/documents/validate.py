"""Upload validation. Type is decided from the file's bytes, never from its name or declared MIME."""
from dataclasses import dataclass

from app.config import settings

PDF, PNG, JPEG = "application/pdf", "image/png", "image/jpeg"


@dataclass
class Rejection:
    code: str  # empty | too_large | unsupported_type | workspace_limit
    message: str


def sniff_mime(data: bytes) -> str | None:
    if b"%PDF-" in data[:1024]:
        return PDF
    if data.startswith(b"\x89PNG\r\n\x1a\n"):
        return PNG
    if data.startswith(b"\xff\xd8\xff"):
        return JPEG
    return None


def validate(data: bytes) -> tuple[str | None, Rejection | None]:
    if not data:
        return None, Rejection("empty", "File is empty")
    if len(data) > settings.max_file_bytes:
        return None, Rejection("too_large", f"File exceeds {settings.max_file_bytes // (1024 * 1024)} MB limit")
    mime = sniff_mime(data)
    if mime is None:
        return None, Rejection("unsupported_type", "Only PDF, PNG and JPEG files are accepted")
    return mime, None
