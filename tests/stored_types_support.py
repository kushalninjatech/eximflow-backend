"""Synthetic files for the stored-only upload types (#812). Synthetic data only."""

from __future__ import annotations

import io
import zipfile


def ooxml(*names: str) -> bytes:
    buf = io.BytesIO()
    with zipfile.ZipFile(buf, "w") as z:
        z.writestr("[Content_Types].xml", "<Types/>")
        for n in names:
            z.writestr(n, "<x/>")
    return buf.getvalue()


def ooxml_with_types(types: str, *names: str) -> bytes:
    buf = io.BytesIO()
    with zipfile.ZipFile(buf, "w") as z:
        z.writestr("[Content_Types].xml", types)
        for n in names:
            z.writestr(n, "<x/>")
    return buf.getvalue()


DOCX = ooxml("word/document.xml")
XLSX = ooxml("xl/workbook.xml")
DOCM = ooxml("word/document.xml", "word/vbaProject.bin")
DOCM_UPPER = ooxml("word/document.xml", "word/VBAPROJECT.BIN")
DOCM_RENAMED = ooxml_with_types(
    '<Types><Override PartName="/word/x.dat" '
    'ContentType="application/vnd.ms-office.vbaProject"/></Types>',
    "word/document.xml",
    "word/x.dat",
)
DOCM_MACRO_TYPE = ooxml_with_types(
    '<Types><Override PartName="/word/document.xml" ContentType="application/vnd.ms-word.'
    'document.macroEnabled.main+xml"/></Types>',
    "word/document.xml",
)
XLSX_MACROSHEET = ooxml("xl/workbook.xml", "xl/macrosheets/sheet1.xml")
XLSM = ooxml("xl/workbook.xml", "xl/vbaProject.bin")
PPTX = ooxml("ppt/presentation.xml")
HEIC = b"\x00\x00\x00\x18ftypheic\x00\x00\x00\x00mif1heic" + b"\x00" * 32
HEIC_MIF1 = b"\x00\x00\x00\x18ftypmif1\x00\x00\x00\x00mif1heic" + b"\x00" * 32
AVIF = b"\x00\x00\x00\x1cftypavif\x00\x00\x00\x00avifmif1miaf" + b"\x00" * 32
OLE = b"\xd0\xcf\x11\xe0\xa1\xb1\x1a\xe1" + b"\x00" * 504
MSG = (
    OLE + "__substg1.0_0037001F".encode("utf-16-le") + "__properties_version1.0".encode("utf-16-le")
)
DOC = OLE + "WordDocument".encode("utf-16-le")
EML = (
    b"From: a@example.com\r\nTo: b@example.com\r\nSubject: Survey\r\n"
    b"Date: Thu, 10 Dec 2026 10:00:00 +0000\r\nMIME-Version: 1.0\r\n\r\nSee attached."
)
TEXT = b"Hello: this is a note\n\nnot an email"

DOCX_MIME = "application/vnd.openxmlformats-officedocument.wordprocessingml.document"
XLSX_MIME = "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet"

STORED = {
    "docx": (DOCX, DOCX_MIME, "survey.docx"),
    "xlsx": (XLSX, XLSX_MIME, "sheet.xlsx"),
    "heic": (HEIC, "image/heic", "photo.heic"),
    "msg": (MSG, "application/vnd.ms-outlook", "mail.msg"),
    "eml": (EML, "message/rfc822", "mail.eml"),
}
