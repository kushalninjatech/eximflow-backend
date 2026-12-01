"""Reading uploaded certificate files (ADR 0104): DGFT JSON with exact decimals, CSV and XLSX,
size and shape limits. Synthetic values only."""

from __future__ import annotations

import io
import json

import pytest
from openpyxl import Workbook

from app.services.payments.certificate_files import (
    CertificateFileError,
    read_certificate_file,
)

LIMITS = {"max_bytes": 1024 * 1024, "max_rows": 100}
ONE = {
    "eBRCNumber": "SYNB0001234A00000031",
    "eBRCDate": "27062026",
    "realisedValueFCC": 122.02,
    "currencyCode": "USD",
    "sbCumInvoiceNumber": 665511.0,
}


def test_json_list_keeps_decimals_exact() -> None:
    data = json.dumps([ONE, {**ONE, "eBRCNumber": "B", "extra": True}]).encode()
    out = read_certificate_file("x.json", data, **LIMITS)
    assert out.format == "json"
    assert out.headers[:5] == (
        "eBRCNumber",
        "eBRCDate",
        "realisedValueFCC",
        "currencyCode",
        "sbCumInvoiceNumber",
    )
    assert "extra" in out.headers
    line, cells = out.rows[0]
    assert line == 1
    assert cells[2] == "122.02"
    assert cells[4] == "665511.0"
    assert out.rows[1][1][out.headers.index("extra")] == "true"


def test_json_single_object_and_envelope() -> None:
    single = read_certificate_file("a.json", json.dumps(ONE).encode(), **LIMITS)
    assert len(single.rows) == 1
    envelope = json.dumps({"status": "ok", "data": [ONE, ONE]}).encode()
    assert len(read_certificate_file("b.txt", envelope, **LIMITS).rows) == 2


def test_json_with_a_bom_and_whitespace() -> None:
    data = b"\xef\xbb\xbf  \n" + json.dumps([ONE]).encode()
    assert read_certificate_file("noext", data, **LIMITS).format == "json"


@pytest.mark.parametrize(
    ("data", "code"),
    [
        (b"", "empty"),
        (b"[1, 2]", "empty"),
        (b"{not json", "unreadable"),
        (b"[]", "empty"),
    ],
)
def test_json_errors(data: bytes, code: str) -> None:
    with pytest.raises(CertificateFileError) as err:
        read_certificate_file("x.json", data, **LIMITS)
    assert err.value.code == code


def test_too_many_json_rows() -> None:
    data = json.dumps([ONE] * 3).encode()
    with pytest.raises(CertificateFileError) as err:
        read_certificate_file("x.json", data, max_bytes=10_000, max_rows=2)
    assert err.value.code == "too_many_rows"


def test_too_large() -> None:
    with pytest.raises(CertificateFileError) as err:
        read_certificate_file("x.csv", b"a" * 2048, max_bytes=1024, max_rows=10)
    assert err.value.code == "too_large"


def test_csv() -> None:
    data = b"eBRCNumber,realisedValueFCC\nA-1,1500.50\nA-2,10\n"
    out = read_certificate_file("ebrc.csv", data, **LIMITS)
    assert out.format == "csv"
    assert out.headers == ("eBRCNumber", "realisedValueFCC")
    assert [(n, c) for n, c in out.rows] == [(2, ("A-1", "1500.50")), (3, ("A-2", "10"))]


def test_xlsx_even_without_an_extension() -> None:
    book = Workbook()
    sheet = book.active
    assert sheet is not None
    sheet.append(["eBRCNumber", "realisedValueFCC", "eBRCDate"])
    sheet.append(["X-1", 122.02, "27062026"])
    buf = io.BytesIO()
    book.save(buf)
    out = read_certificate_file("download", buf.getvalue(), **LIMITS)
    assert out.format == "xlsx"
    assert out.rows[0][1] == ("X-1", "122.02", "27062026")


def test_unreadable_spreadsheet() -> None:
    with pytest.raises(CertificateFileError) as err:
        read_certificate_file("x.xlsx", b"PK\x03\x04broken", **LIMITS)
    assert err.value.code == "unreadable"


@pytest.mark.parametrize(
    ("name", "data", "code"),
    [
        ("ebrc.xls", b"anything", "unsupported_type"),
        ("ebrc.pdf", b"%PDF-1.7", "unsupported_type"),
        ("noext", b"\x00\x01binary", "unreadable"),
    ],
)
def test_other_files_are_refused(name: str, data: bytes, code: str) -> None:
    with pytest.raises(CertificateFileError) as err:
        read_certificate_file(name, data, **LIMITS)
    assert err.value.code == code
