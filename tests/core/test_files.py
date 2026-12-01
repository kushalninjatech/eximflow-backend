"""Upload type sniffing and file names."""

from __future__ import annotations

import pytest

from app.core.files import JPEG, PDF, PNG, TIFF, safe_filename, sha256_hex, sniff_mime
from tests.synthetic_documents import image, pdf


@pytest.mark.parametrize(
    ("data", "expected"),
    [
        (b"%PDF-1.7\n...", PDF),
        (b"\x00\x00junk before the header %PDF-1.4", PDF),
        (b"\x89PNG\r\n\x1a\n\x00", PNG),
        (b"\xff\xd8\xff\xe0", JPEG),
        (b"II*\x00rest", TIFF),
        (b"MM\x00*rest", TIFF),
        (b"<html>", None),
        (b"PK\x03\x04 zip", None),
        (b"", None),
        (b"GIF89a", None),
    ],
)
def test_sniff_mime(data: bytes, expected: str | None) -> None:
    assert sniff_mime(data) == expected


def test_sniffs_real_files() -> None:
    assert sniff_mime(pdf()) == PDF
    assert sniff_mime(image("PNG")) == PNG
    assert sniff_mime(image("JPEG")) == JPEG
    assert sniff_mime(image("TIFF")) == TIFF


def test_pdf_header_far_into_the_file_is_not_a_pdf() -> None:
    assert sniff_mime(b"x" * 2000 + b"%PDF-1.4") is None


@pytest.mark.parametrize(
    ("raw", "expected"),
    [
        ("BL draft.pdf", "BL draft.pdf"),
        ("../../etc/passwd", "passwd"),
        ("C:\\Users\\ops\\invoice.pdf", "invoice.pdf"),
        ("  .hidden.pdf ", "hidden.pdf"),
        ("bad\x00name\n.pdf", "badname.pdf"),
        ("", "document"),
        (None, "document"),
        ("...", "document"),
        ("Rechnung Müller.pdf", "Rechnung Müller.pdf"),
    ],
)
def test_safe_filename(raw: str | None, expected: str) -> None:
    assert safe_filename(raw) == expected


def test_long_filename_keeps_its_extension() -> None:
    name = safe_filename("a" * 400 + ".pdf")
    assert len(name) == 255
    assert name.endswith(".pdf")
    assert len(safe_filename("b" * 400)) == 255


def test_sha256_hex() -> None:
    assert sha256_hex(b"") == "e3b0c44298fc1c149afbf4c8996fb92427ae41e4649b934ca495991b7852b855"
