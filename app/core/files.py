"""File type detection and safe file names for uploads (ADR 0030). Pure.

The type is decided from the file's first bytes, never from the name or the client's
Content-Type, which anyone can set.
"""

from __future__ import annotations

import hashlib
import unicodedata
from typing import Final

PDF: Final = "application/pdf"
PNG: Final = "image/png"
JPEG: Final = "image/jpeg"
TIFF: Final = "image/tiff"

ALLOWED_MIME_TYPES: Final = frozenset({PDF, PNG, JPEG, TIFF})
IMAGE_MIME_TYPES: Final = frozenset({PNG, JPEG, TIFF})

_SIGNATURES: Final[tuple[tuple[bytes, str], ...]] = (
    (b"%PDF-", PDF),
    (b"\x89PNG\r\n\x1a\n", PNG),
    (b"\xff\xd8\xff", JPEG),
    (b"II*\x00", TIFF),
    (b"MM\x00*", TIFF),
)
# Some PDF writers put junk before the header; readers accept it within the first KiB.
_PDF_HEADER_WINDOW = 1024
MAX_FILENAME = 255


def sniff_mime(data: bytes) -> str | None:
    """The supported type `data` really is, or None."""
    for signature, mime in _SIGNATURES:
        if data.startswith(signature):
            return mime
    if b"%PDF-" in data[:_PDF_HEADER_WINDOW]:
        return PDF
    return None


def sha256_hex(data: bytes) -> str:
    return hashlib.sha256(data).hexdigest()


def safe_filename(name: str | None, *, fallback: str = "document") -> str:
    """The name as shown back to people: no directories, control characters or surrounding
    space; at most 255 characters with the extension kept."""
    raw = unicodedata.normalize("NFC", name or "")
    base = raw.replace("\\", "/").rsplit("/", 1)[-1]
    cleaned = "".join(c for c in base if c.isprintable()).strip().strip(".")
    if not cleaned:
        return fallback
    if len(cleaned) <= MAX_FILENAME:
        return cleaned
    stem, dot, ext = cleaned.rpartition(".")
    if dot and 0 < len(ext) <= 10:
        return stem[: MAX_FILENAME - len(ext) - 1] + "." + ext
    return cleaned[:MAX_FILENAME]
