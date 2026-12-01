"""India e-BRC rows (ADR 0104), written before the reader: the DGFT `fetchEBRCDetails` field names
(eBRC technical specification v1.3 §5.6.2) and the labels printed on an e-BRC, day-first dates,
exact amounts, per-line issues. All values are synthetic."""

from __future__ import annotations

from datetime import date
from decimal import Decimal

import pytest

from app.core.payment_constants import CertificateStatus
from app.packs.base import CertificateFormatError
from app.packs.in_.ebrc import EBRC_FORMAT, read_ebrc

API = (
    "eBRCNumber",
    "eBRCDate",
    "eBRCStatus",
    "billNo",
    "sbCumInvoiceNumber",
    "sbCumInvoiceDate",
    "realisedValueFCC",
    "currencyCode",
    "realizationDt",
    "brcUtilStatus",
)


def _row(**overrides: str | None) -> list[str | None]:
    base: dict[str, str | None] = {
        "eBRCNumber": "SYNB0001234A00000031",
        "eBRCDate": "27062026",
        "eBRCStatus": "F",
        "billNo": "INV/26-27/0007",
        "sbCumInvoiceNumber": "7800001",
        "sbCumInvoiceDate": "01062026",
        "realisedValueFCC": "12405.00",
        "currencyCode": "USD",
        "realizationDt": "20062026",
        "brcUtilStatus": "Available",
    }
    base.update(overrides)
    return [base[h] for h in API]


def test_reads_the_documented_api_fields() -> None:
    parsed = read_ebrc(API, [(2, _row())])
    assert parsed.issues == ()
    (row,) = parsed.rows
    assert row.line_no == 2
    assert row.number == "SYNB0001234A00000031"
    assert row.issued_on == date(2026, 6, 27)
    assert row.status is CertificateStatus.ACTIVE
    assert row.bill_ref == "INV/26-27/0007"
    assert row.declaration_ref == "7800001"
    assert row.declaration_date == date(2026, 6, 1)
    assert row.amount == Decimal("12405.00")
    assert row.currency == "USD"
    assert row.realised_on == date(2026, 6, 20)
    assert row.utilisation == "Available"
    assert row.raw["eBRCNumber"] == "SYNB0001234A00000031"


def test_reads_the_labels_printed_on_the_certificate() -> None:
    headers = (
        "Bank Realisation Certificate No.",
        "Date",
        "Shipping Bill / Invoice No.",
        "Shipping Bill / Invoice Date",
        "Shipping Bill Port",
        "Bill ID No.",
        "Total Realised Value",
        "Net Realised Value",
        "Currency of Realisation",
        "Date of Realisation of Money by Bank",
    )
    row = [
        "SYNB0001234A00000032",
        "2026-06-27",
        "7800002",
        "01/06/2026",
        "innsa1",
        "B-77",
        "1,500.50",
        "1,480.50",
        "usd",
        "15-Jun-2026",
    ]
    parsed = read_ebrc(headers, [(5, row)])
    assert parsed.issues == ()
    (r,) = parsed.rows
    assert (r.number, r.declaration_ref, r.port_code, r.bill_ref) == (
        "SYNB0001234A00000032",
        "7800002",
        "INNSA1",
        "B-77",
    )
    # The total realised value is preferred over the net one (ADR 0104, TODO(verify)).
    assert r.amount == Decimal("1500.50")
    assert r.currency == "USD"
    assert r.issued_on == date(2026, 6, 27)
    assert r.declaration_date == date(2026, 6, 1)
    assert r.realised_on == date(2026, 6, 15)


def test_short_header_names() -> None:
    headers = ("BRC No", "BRC Date", "Bill No", "Realised Value", "Currency", "Realisation Date")
    parsed = read_ebrc(headers, [(2, ["B1", "01072026", "X1", "10", "EUR", "30062026"])])
    assert parsed.rows[0].issued_on == date(2026, 7, 1)


@pytest.mark.parametrize(
    ("text", "expected"),
    [
        ("27062026", date(2026, 6, 27)),
        ("27-06-2026", date(2026, 6, 27)),
        ("27/06/2026", date(2026, 6, 27)),
        ("27.06.2026", date(2026, 6, 27)),
        ("7/6/2026", date(2026, 6, 7)),
        ("27-Jun-2026", date(2026, 6, 27)),
        ("27 JUN 2026", date(2026, 6, 27)),
        ("2026-06-27", date(2026, 6, 27)),
        ("2026-06-27T00:00:00", date(2026, 6, 27)),
        ("29022028", date(2028, 2, 29)),
    ],
)
def test_dates_are_day_first(text: str, expected: date) -> None:
    parsed = read_ebrc(API, [(2, _row(eBRCDate=text))])
    assert parsed.rows[0].issued_on == expected


@pytest.mark.parametrize("text", ["31022026", "2026/13/01", "June 27", "13-13-2026", "20260627"])
def test_a_bad_date_is_a_line_issue(text: str) -> None:
    parsed = read_ebrc(API, [(2, _row(eBRCDate=text))])
    assert parsed.rows == ()
    (issue,) = parsed.issues
    assert (issue.line_no, issue.code) == (2, "bad_date")
    assert "eBRCDate" in issue.detail or "date" in issue.detail.lower()


@pytest.mark.parametrize(
    ("text", "expected"),
    [
        ("12405", Decimal("12405")),
        ("12405.5", Decimal("12405.5")),
        ("12,405.55", Decimal("12405.55")),
        (" 0.01 ", Decimal("0.01")),
        ("122.02", Decimal("122.02")),
    ],
)
def test_amounts_are_exact(text: str, expected: Decimal) -> None:
    parsed = read_ebrc(API, [(2, _row(realisedValueFCC=text))])
    assert parsed.rows[0].amount == expected
    assert isinstance(parsed.rows[0].amount, Decimal)


@pytest.mark.parametrize("text", ["0", "-5", "abc", "1.2.3", "12.345", "1e3", "NaN", "Infinity"])
def test_bad_amounts_are_line_issues(text: str) -> None:
    parsed = read_ebrc(API, [(3, _row(realisedValueFCC=text))])
    assert parsed.rows == ()
    assert [(i.line_no, i.code) for i in parsed.issues] == [(3, "bad_amount")]


def test_amount_precision_follows_the_currency() -> None:
    ok = read_ebrc(API, [(2, _row(realisedValueFCC="1500", currencyCode="JPY"))])
    assert ok.rows[0].amount == Decimal("1500")
    bad = read_ebrc(API, [(2, _row(realisedValueFCC="1500.5", currencyCode="JPY"))])
    assert [i.code for i in bad.issues] == ["bad_amount"]


@pytest.mark.parametrize("code", ["US", "USDX", "XXX", "123"])
def test_currency_must_be_iso_4217(code: str) -> None:
    parsed = read_ebrc(API, [(2, _row(currencyCode=code))])
    assert [i.code for i in parsed.issues] == ["bad_currency"]


@pytest.mark.parametrize(
    ("text", "status"),
    [
        ("F", CertificateStatus.ACTIVE),
        ("A", CertificateStatus.ACTIVE),
        ("Active", CertificateStatus.ACTIVE),
        ("", CertificateStatus.ACTIVE),
        (None, CertificateStatus.ACTIVE),
        ("C", CertificateStatus.CANCELLED),
        ("Cancelled", CertificateStatus.CANCELLED),
        ("CANCELED", CertificateStatus.CANCELLED),
    ],
)
def test_status(text: str | None, status: CertificateStatus) -> None:
    parsed = read_ebrc(API, [(2, _row(eBRCStatus=text))])
    assert parsed.rows[0].status is status


def test_unknown_status_is_a_line_issue() -> None:
    parsed = read_ebrc(API, [(2, _row(eBRCStatus="Z"))])
    assert [i.code for i in parsed.issues] == ["status_unknown"]


def test_float_artifacts_in_references_are_removed() -> None:
    """The specification's own sample sends `"sbCumInvoiceNumber": 665511.0`."""
    parsed = read_ebrc(API, [(2, _row(sbCumInvoiceNumber="665511.0", billNo="56.00"))])
    assert parsed.rows[0].declaration_ref == "665511"
    assert parsed.rows[0].bill_ref == "56"


@pytest.mark.parametrize(
    ("field", "code"),
    [
        ("eBRCNumber", "missing_value"),
        ("eBRCDate", "missing_value"),
        ("realisedValueFCC", "missing_value"),
        ("currencyCode", "missing_value"),
        ("realizationDt", "missing_value"),
    ],
)
def test_required_values(field: str, code: str) -> None:
    parsed = read_ebrc(API, [(4, _row(**{field: "  "}))])
    assert parsed.rows == ()
    (issue,) = parsed.issues
    assert (issue.line_no, issue.code) == (4, code)


def test_a_row_needs_a_shipping_bill_or_a_bill_number() -> None:
    parsed = read_ebrc(API, [(2, _row(billNo=None, sbCumInvoiceNumber=""))])
    assert [i.code for i in parsed.issues] == ["no_reference"]
    only_bill = read_ebrc(API, [(2, _row(sbCumInvoiceNumber=None, sbCumInvoiceDate=None))])
    assert only_bill.rows[0].bill_ref == "INV/26-27/0007"
    assert only_bill.rows[0].declaration_ref is None


def test_a_number_twice_in_one_file_is_reported_once() -> None:
    parsed = read_ebrc(API, [(2, _row()), (3, _row()), (4, _row(eBRCNumber="OTHER-1"))])
    assert [r.line_no for r in parsed.rows] == [2, 4]
    assert [(i.line_no, i.code) for i in parsed.issues] == [(3, "duplicate_in_file")]


def test_good_rows_survive_bad_ones() -> None:
    parsed = read_ebrc(
        API, [(2, _row(eBRCNumber="A-1")), (3, _row(eBRCNumber="A-2", eBRCDate="x"))]
    )
    assert [r.number for r in parsed.rows] == ["A-1"]
    assert [i.line_no for i in parsed.issues] == [3]


def test_values_are_trimmed_and_limited() -> None:
    parsed = read_ebrc(API, [(2, _row(eBRCNumber="  SYN-1  ", billNo="x" * 65))])
    assert parsed.rows == ()
    assert [i.code for i in parsed.issues] == ["too_long"]
    ok = read_ebrc(API, [(2, _row(eBRCNumber="  SYN-1  "))])
    assert ok.rows[0].number == "SYN-1"


@pytest.mark.parametrize(
    "headers",
    [
        ("Invoice", "Amount", "Date"),
        ("eBRCNumber", "eBRCDate", "currencyCode", "realizationDt", "billNo"),  # no value
        ("eBRCNumber", "eBRCDate", "realisedValueFCC", "currencyCode", "realizationDt"),  # no ref
    ],
)
def test_unrecognised_columns_refuse_the_file(headers: tuple[str, ...]) -> None:
    with pytest.raises(CertificateFormatError) as err:
        read_ebrc(headers, [])
    assert err.value.code == "columns_missing"
    assert err.value.detail


def test_headers_ignore_case_spacing_and_punctuation() -> None:
    headers = tuple("-".join(h.upper()) for h in API)
    parsed = read_ebrc(headers, [(2, _row())])
    assert parsed.issues == ()
    assert parsed.rows[0].number == "SYNB0001234A00000031"


def test_short_rows_are_padded() -> None:
    parsed = read_ebrc(API, [(2, _row()[:8])])  # no realisation date or utilisation
    assert [i.code for i in parsed.issues] == ["missing_value"]


def test_the_format_completes_the_ebrc_issued_stage() -> None:
    assert EBRC_FORMAT.name == "e-BRC"
    assert EBRC_FORMAT.completes_stage == "ebrc_issued"
    assert EBRC_FORMAT.reader is read_ebrc
    assert all(s.startswith("https://") for s in EBRC_FORMAT.sources)
