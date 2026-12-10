"""sniff_stored_mime (#812): five stored-only types by their bytes; look-alikes refused; the other
sniff_mime callers keep refusing them."""

from __future__ import annotations

import pytest

from app.core import images
from app.core.files import (
    DOCX,
    EML,
    HEIC,
    MSG,
    XLSX,
    sniff_mime,
    sniff_stored_mime,
)
from app.models.onboarding_import import SourceKind
from app.services.onboarding_import_service import classify
from tests import stored_types_support as s
from tests.synthetic_documents import image, pdf


@pytest.mark.parametrize(
    ("data", "expected"),
    [
        (s.DOCX, DOCX),
        (s.XLSX, XLSX),
        (s.HEIC, HEIC),
        (s.HEIC_MIF1, HEIC),
        (s.MSG, MSG),
        (s.EML, EML),
        (s.EML.replace(b"\r\n", b"\n"), EML),
        (pdf(), "application/pdf"),
        (image("PNG"), "image/png"),
        (image("JPEG"), "image/jpeg"),
        (image("TIFF"), "image/tiff"),
    ],
)
def test_sniff_stored_mime(data: bytes, expected: str) -> None:
    assert sniff_stored_mime(data) == expected
    if expected not in (DOCX, XLSX, HEIC, MSG, EML):
        assert sniff_stored_mime(data) == sniff_mime(data)


@pytest.mark.parametrize(
    "data",
    [
        s.DOCM,
        s.XLSM,
        s.DOCM_UPPER,
        s.DOCM_RENAMED,
        s.DOCM_MACRO_TYPE,
        s.XLSX_MACROSHEET,
        s.PPTX,
        b"PK\x03\x04" + b"\x00" * 64,
        s.AVIF,
        s.OLE,
        s.DOC,
        b"<html><body>hi</body></html>",
        s.TEXT,
        b"",
        b"From: a@example.com\r\n\r\nbody",  # no date, message-id, received or mime-version
        b"Date: x\r\nTo: y\r\n\r\nbody",  # no From
        b"From: a@example.com\nDate: x\n",  # no blank line
        b" From: a@example.com\nDate: x\n\nbody",  # first line folded
        b"From: a@example.com\nDate: x\nnot a field\n\nbody",
        b"From: a@example.com\nDate: x\n\n" + b"\x00",
        b"From: a@example.com\x00\nDate: x\n\nbody",
    ],
)
def test_refused_lookalikes(data: bytes) -> None:
    assert sniff_stored_mime(data) is None


def test_other_callers_still_refuse() -> None:
    for data in (s.DOCX, s.XLSX, s.HEIC, s.MSG, s.EML):
        assert sniff_mime(data) is None
    assert images.image_info(s.HEIC) is None
    assert classify(s.DOCX, "a.docx") == (SourceKind.UNSUPPORTED, "application/octet-stream")
    assert classify(s.XLSX, "a.xlsx") == (SourceKind.SPREADSHEET, s.XLSX_MIME)
