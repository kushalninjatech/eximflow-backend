"""File type detection and safe file names for uploads (ADR 0030). Pure.

The type is decided from the file's first bytes, never from the name or the client's
Content-Type, which anyone can set.
"""

from __future__ import annotations

import hashlib
import io
import re
import unicodedata
import zipfile
from typing import Final

PDF: Final = "application/pdf"
PNG: Final = "image/png"
JPEG: Final = "image/jpeg"
TIFF: Final = "image/tiff"

HEIC: Final = "image/heic"
DOCX: Final = "application/vnd.openxmlformats-officedocument.wordprocessingml.document"
XLSX: Final = "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet"
MSG: Final = "application/vnd.ms-outlook"
EML: Final = "message/rfc822"

ALLOWED_MIME_TYPES: Final = frozenset({PDF, PNG, JPEG, TIFF})
IMAGE_MIME_TYPES: Final = frozenset({PNG, JPEG, TIFF})
STORED_ONLY_MIME_TYPES: Final = frozenset({HEIC, DOCX, XLSX, MSG, EML})  # stored, never rendered
DOCUMENT_MIME_TYPES: Final = ALLOWED_MIME_TYPES | STORED_ONLY_MIME_TYPES  # what an upload takes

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


_HEIC_BRANDS: Final = frozenset({b"heic", b"heix", b"heim", b"heis", b"hevc", b"hevx"})
_HEIC_GENERIC_BRANDS: Final = frozenset({b"mif1", b"msf1"})
_ZIP_MAGIC: Final = b"PK\x03\x04"
_OLE_MAGIC: Final = b"\xd0\xcf\x11\xe0\xa1\xb1\x1a\xe1"
_MSG_MARKERS: Final = (
    "__substg1.0_".encode("utf-16-le"),
    "__properties_version1.0".encode("utf-16-le"),
)
_EML_WINDOW = 65536
_EML_FIELD: Final = re.compile(rb"^[!-9;-~]+:")
_EML_ANCHORS: Final = frozenset({"date", "message-id", "received", "mime-version"})


def _is_heic(data: bytes) -> bool:
    if len(data) < 16 or data[4:8] != b"ftyp":
        return False
    major = data[8:12]
    if major in _HEIC_BRANDS:
        return True
    if major not in _HEIC_GENERIC_BRANDS:
        return False
    box_size = int.from_bytes(data[0:4], "big")
    end = min(box_size, 64)
    return any(data[i : i + 4] in _HEIC_BRANDS for i in range(16, end - 3, 4))


_MAX_CONTENT_TYPES = 2**20
_MACRO_CONTENT_MARKERS: Final = (b"macroenabled", b"vbaproject")


def _ooxml_type(data: bytes) -> str | None:
    """DOCX or XLSX without macros, else None. Part names are compared in lower case (Office
    does); a macro part, an Excel 4.0 macro sheet or a content type that declares macros refuses."""
    if not data.startswith(_ZIP_MAGIC):
        return None
    try:
        with zipfile.ZipFile(io.BytesIO(data)) as z:
            infos = {i.filename.lower(): i for i in z.infolist()}
            if "[content_types].xml" not in infos:
                return None
            for name in infos:
                if "macrosheets/" in name or (name.endswith(".bin") and "vba" in name):
                    return None
            if infos["[content_types].xml"].file_size > _MAX_CONTENT_TYPES:
                return None
            with z.open(infos["[content_types].xml"]) as f:
                declared = f.read(_MAX_CONTENT_TYPES + 1)
    except (zipfile.BadZipFile, ValueError, OSError, RuntimeError, NotImplementedError):
        return None
    if len(declared) > _MAX_CONTENT_TYPES:
        return None
    lowered = declared.lower()
    if any(m in lowered for m in _MACRO_CONTENT_MARKERS):
        return None
    if "word/document.xml" in infos:
        return DOCX
    if "xl/workbook.xml" in infos:
        return XLSX
    return None


def _is_msg(data: bytes) -> bool:
    return data.startswith(_OLE_MAGIC) and all(m in data for m in _MSG_MARKERS)


def _is_eml(data: bytes) -> bool:
    head = data[:_EML_WINDOW]
    if b"\x00" in head:
        return False
    ends = [i for i in (head.find(b"\r\n\r\n"), head.find(b"\n\n")) if i >= 0]
    if not ends:
        return False
    names: set[str] = set()
    for n, raw in enumerate(head[: min(ends)].split(b"\n")):
        line = raw[:-1] if raw.endswith(b"\r") else raw
        if line[:1] in (b" ", b"\t"):
            if n == 0:
                return False
            continue
        if not _EML_FIELD.match(line):
            return False
        names.add(line.split(b":", 1)[0].decode("ascii").lower())
    return "from" in names and bool(names & _EML_ANCHORS)


def sniff_stored_mime(data: bytes) -> str | None:
    """`sniff_mime(data)`, else one of STORED_ONLY_MIME_TYPES, else None."""
    mime = sniff_mime(data)
    if mime is not None:
        return mime
    if _is_heic(data):
        return HEIC
    ooxml = _ooxml_type(data)
    if ooxml is not None:
        return ooxml
    if _is_msg(data):
        return MSG
    if _is_eml(data):
        return EML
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
