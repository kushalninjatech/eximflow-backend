"""Bank statement parsing: CSV and SWIFT MT940 (synthetic samples only)."""

from __future__ import annotations

from datetime import date
from decimal import Decimal

import pytest

from app.services.payments.statements import (
    StatementError,
    StatementFormat,
    detect_format,
    parse_amount,
    parse_csv,
    parse_date,
    parse_mt940,
    parse_statement,
)

MT940 = """\
{1:F01SYNTHBANKAXXX0000000000}{2:I940SYNTHBANKXXXXN}{4:
:20:STMT-2026-11-30
:25:SYNTH0001/123456789
:28C:00042/001
:60F:C261128USD1000,00
:61:2611281128CD12450,00NTRFINV-0418//FT26332ABC01
INV/26-27/0418
:86:/ORDP//NAME/RHEIN CHEMIE SYNTHETIC GMBH/REMI/INV 26-27 0418 PI 088
:61:261129D250,00NCHGNONREF//CHG0001
:86:Bank charges
:61:261130C3000,NTRFNONREF//FT26334XYZ09
:86:?20PAYMENT INV 0421?21PART 1?32BUSAN TEXTILE?33SYNTHETIC CO
:61:261130RD99,50NMSCREVERSAL//REV0001
:86:Reversal of debit
:62F:C261130USD16299,50
-}"""


def test_detects_formats() -> None:
    assert detect_format(MT940) is StatementFormat.MT940
    assert detect_format("Value date,Amount,Currency\n2026-11-30,10,USD\n") is StatementFormat.CSV


def test_mt940_keeps_credits_and_counts_debits() -> None:
    parsed = parse_mt940(MT940)
    assert parsed.format is StatementFormat.MT940
    assert parsed.account == "SYNTH0001/123456789"
    assert [line.amount for line in parsed.lines] == [
        Decimal("12450.00"),
        Decimal("3000"),
        Decimal("99.50"),
    ]
    assert parsed.skipped_debits == 1
    assert all(line.currency == "USD" for line in parsed.lines)
    assert parsed.issues == ()


def test_mt940_fields() -> None:
    first, second, third = parse_mt940(MT940).lines
    assert first.value_date == date(2026, 11, 28)
    assert first.customer_reference == "INV-0418"
    assert first.bank_reference == "FT26332ABC01"
    assert first.payer_name == "RHEIN CHEMIE SYNTHETIC GMBH"
    assert first.description is not None
    assert "INV 26-27 0418" in first.description
    assert "INV/26-27/0418" in first.description  # supplementary details of :61:
    assert second.customer_reference is None  # NONREF
    assert second.payer_name == "BUSAN TEXTILE SYNTHETIC CO"
    assert second.description == "PAYMENT INV 0421 PART 1"
    assert third.bank_reference == "REV0001"


def test_mt940_currency_comes_from_opening_balance() -> None:
    text = MT940.replace(":60F:C261128USD1000,00", ":60M:C261128EUR1000,00")
    assert {line.currency for line in parse_mt940(text).lines} == {"EUR"}


def test_mt940_without_currency_reports_issue() -> None:
    text = "\n".join(line for line in MT940.splitlines() if not line.startswith(":60F:"))
    parsed = parse_mt940(text)
    assert parsed.lines == ()
    assert {i.code for i in parsed.issues} == {"no_currency"}


def test_mt940_bad_line_is_reported_not_fatal() -> None:
    text = MT940.replace(":61:261129D250,00NCHGNONREF//CHG0001", ":61:BROKEN")
    parsed = parse_mt940(text)
    assert len(parsed.lines) == 3
    assert [i.code for i in parsed.issues] == ["bad_line"]


def test_mt940_rejects_text_without_statement_lines() -> None:
    with pytest.raises(StatementError):
        parse_mt940(":20:X\n:25:Y\n")


CSV_SIGNED = """\
Synthetic Bank plc - account statement
Account,SYNTH-0001
Value Date,Description,Reference,Remitter,Amount,Currency
30/11/2026,INV/26-27/0418 PI 088,FT26332ABC01,Rhein Chemie Synthetic GmbH,"12,450.00",USD
30/11/2026,Bank charges,CHG1,,-25.00,USD
01/12/2026,Payment INV 0421,FT26335QQ,Busan Textile Synthetic,(10.00),USD
02/12/2026,Advance PI 090,FT26336RR,Al Noor Synthetic,"3,000",usd
"""


def test_csv_signed_amount_column() -> None:
    parsed = parse_csv(CSV_SIGNED)
    assert parsed.format is StatementFormat.CSV
    assert [(line.amount, line.currency) for line in parsed.lines] == [
        (Decimal("12450.00"), "USD"),
        (Decimal("3000"), "USD"),
    ]
    assert parsed.skipped_debits == 2
    first = parsed.lines[0]
    assert first.value_date == date(2026, 11, 30)
    assert first.bank_reference == "FT26332ABC01"
    assert first.payer_name == "Rhein Chemie Synthetic GmbH"
    assert first.description == "INV/26-27/0418 PI 088"
    assert first.line_no == 4


CSV_SPLIT = """\
Date;Narrative;Debit;Credit;Ccy
2026-11-30;REMIT EUR SCHELDT SYNTHETIC INV 0412;;"5.400,00";EUR
2026-11-30;FEES;"12,50";;EUR
"""


def test_csv_credit_debit_columns_and_semicolons() -> None:
    parsed = parse_csv(CSV_SPLIT)
    assert [line.amount for line in parsed.lines] == [Decimal("5400.00")]
    assert parsed.lines[0].currency == "EUR"
    assert parsed.skipped_debits == 1


def test_csv_default_currency_and_cr_dr_column() -> None:
    text = "Txn Date,Details,Amount,Type\n05-Nov-2026,Advance,500.00,CR\n06-Nov-2026,Fee,5,DR\n"
    parsed = parse_csv(text, default_currency="AED")
    assert [(line.amount, line.currency) for line in parsed.lines] == [(Decimal("500.00"), "AED")]
    assert parsed.lines[0].value_date == date(2026, 11, 5)
    assert parsed.skipped_debits == 1


def test_csv_without_currency_or_default_reports_issue() -> None:
    parsed = parse_csv("Date,Amount\n2026-11-30,10\n")
    assert parsed.lines == ()
    assert [i.code for i in parsed.issues] == ["no_currency"]


def test_csv_bad_rows_are_reported() -> None:
    text = "Date,Amount,Currency\nyesterday,10,USD\n2026-11-30,ten,USD\n2026-11-30,,USD\n"
    parsed = parse_csv(text)
    assert parsed.lines == ()
    assert [i.code for i in parsed.issues] == ["bad_date", "bad_amount", "bad_amount"]
    assert [i.line_no for i in parsed.issues] == [2, 3, 4]


def test_csv_without_header_is_an_error() -> None:
    with pytest.raises(StatementError) as err:
        parse_csv("foo,bar\n1,2\n")
    assert err.value.code == "csv_no_header"


def test_parse_statement_decodes_bytes() -> None:
    parsed = parse_statement(("﻿" + CSV_SIGNED).encode())
    assert len(parsed.lines) == 2
    assert parse_statement(MT940.encode("latin-1")).format is StatementFormat.MT940


def test_parse_statement_refuses_empty() -> None:
    with pytest.raises(StatementError):
        parse_statement(b"   ")


@pytest.mark.parametrize(
    ("raw", "expected"),
    [
        ("1234.56", Decimal("1234.56")),
        ("1,234.56", Decimal("1234.56")),
        ("1.234,56", Decimal("1234.56")),
        ("1234,56", Decimal("1234.56")),
        ("1,234", Decimal("1234")),
        ("1,234,567", Decimal("1234567")),
        ("(99.10)", Decimal("-99.10")),
        ("-5", Decimal("-5")),
        ("USD 10.00", Decimal("10.00")),
        ("$ 10", Decimal("10")),
        ("10.00 CR", Decimal("10.00")),
        ("10.00 DR", Decimal("-10.00")),
        ("", None),
        ("abc", None),
        ("1.2.3", None),
    ],
)
def test_parse_amount(raw: str, expected: Decimal | None) -> None:
    assert parse_amount(raw) == expected


@pytest.mark.parametrize(
    ("raw", "expected"),
    [
        ("2026-11-30", date(2026, 11, 30)),
        ("30/11/2026", date(2026, 11, 30)),
        ("30-11-2026", date(2026, 11, 30)),
        ("30.11.2026", date(2026, 11, 30)),
        ("20261130", date(2026, 11, 30)),
        ("30-Nov-2026", date(2026, 11, 30)),
        ("30 Nov 2026", date(2026, 11, 30)),
        ("31/02/2026", None),
        ("11/30/2026", None),
        ("", None),
    ],
)
def test_parse_date(raw: str, expected: date | None) -> None:
    assert parse_date(raw) == expected
