"""India: GSTR-1 Table 6A read back for the IGST refund pre-check (#864). Synthetic payloads."""

from __future__ import annotations

import json
import time
from datetime import date
from decimal import Decimal

import pytest

from app.packs.in_.gstr1 import MAX_LINES, parse_gstr1
from app.packs.tax_returns import TaxReturnFormatError
from tests.packs.gstr1_samples import GSTIN, dump, example, gstr1, invoice


def test_parses_table_6a_lines() -> None:
    body = example()
    body["gstin"] = GSTIN.lower()  # stored upper-cased
    body["exp"].append(
        {
            "exp_typ": "WOPAY",
            "inv": [
                {
                    "inum": "EXP/26-27/050",
                    "idt": "28-11-2026",
                    "val": 250000,
                    "sbpcode": " inmaa1 ",
                    "sbnum": "7812345",
                    "sbdt": "30-11-2026",
                    "itms": [
                        {"txval": 100000.5, "rt": 0, "iamt": 0, "csamt": 0},
                        {"txval": 149999.5, "rt": 0, "csamt": 12.25},
                    ],
                }
            ],
        }
    )
    parsed = parse_gstr1(dump(body))
    assert parsed.header.tax_id == GSTIN
    assert parsed.header.period == "2026-11"
    assert [ln.line_no for ln in parsed.lines] == [1, 2, 3]
    first, second, third = parsed.lines
    assert first.tax_paid is True
    assert first.invoice_number == "EXP/26-27/041"
    assert first.invoice_date == date(2026, 11, 5)
    assert first.invoice_value == Decimal("1050000.00")
    assert isinstance(first.invoice_value, Decimal)
    assert (first.port_code, first.declaration_number) == ("INMUN1", "7801234")
    assert first.declaration_date == date(2026, 11, 7)
    assert (first.taxable_value, first.tax_amount) == (Decimal("1000000"), Decimal("180000"))
    assert first.cess_amount == Decimal(0)
    assert second.invoice_number == "EXP/26-27/044"
    assert second.tax_amount == Decimal("72000")
    # WOPAY: without payment; amounts summed over the items, a missing item amount skipped.
    assert third.tax_paid is False
    assert third.port_code == "INMAA1"
    assert third.taxable_value == Decimal("250000.0")
    assert third.tax_amount == Decimal(0)
    assert third.cess_amount == Decimal("12.25")


def test_accepts_ex_tp_and_numeric_sbnum() -> None:
    body = gstr1(invoice(sbnum=7801234), key="ex_tp", exp_typ="wopay")
    [line] = parse_gstr1(dump(body)).lines
    assert line.declaration_number == "7801234"
    assert line.tax_paid is False
    # A whole-number float is still the number; a bad date is unknown, not a crash.
    body = gstr1(invoice(sbnum=7801234.0, idt="2026-11-05"))
    [line] = parse_gstr1(json.dumps(body, default=float).encode()).lines
    assert line.declaration_number == "7801234"
    assert line.invoice_date is None


@pytest.mark.parametrize(
    ("data", "code"),
    [
        (b"\x00\x01 not json", "unreadable"),
        (b"[1, 2, 3]", "not_gstr1"),
        (json.dumps({"fp": "112026", "exp": []}).encode(), "not_gstr1"),
        (json.dumps({"gstin": GSTIN, "exp": []}).encode(), "not_gstr1"),
        (json.dumps({"gstin": GSTIN, "fp": "132026"}).encode(), "not_gstr1"),
        (json.dumps({"gstin": GSTIN, "fp": "112026", "exp": {"inv": []}}).encode(), "not_gstr1"),
        (dump(gstr1(invoice(), exp_typ="SEZ")), "bad_export_type"),
        (dump(gstr1(invoice(inum=""))), "bad_invoice"),
        (dump(gstr1(invoice(iamt=-5))), "bad_amount"),
        (dump(gstr1(invoice(iamt="lots"))), "bad_amount"),
        (dump(gstr1(invoice(sbnum="9" * 40))), "bad_value"),
    ],
    ids=[
        "not_json",
        "a_list",
        "no_gstin",
        "no_fp",
        "bad_fp",
        "exp_not_a_list",
        "bad_export_type",
        "no_invoice_number",
        "negative_amount",
        "text_amount",
        "sb_number_too_long",
    ],
)
def test_refuses_non_gstr1(data: bytes, code: str) -> None:
    with pytest.raises(TaxReturnFormatError) as err:
        parse_gstr1(data)
    assert err.value.code == code
    assert err.value.detail


def test_too_many_lines() -> None:
    many = [invoice(f"EXP/{n}") for n in range(MAX_LINES + 1)]
    with pytest.raises(TaxReturnFormatError) as err:
        parse_gstr1(dump(gstr1(*many)))
    assert err.value.code == "too_many_lines"
    assert len(parse_gstr1(dump(gstr1(*many[:MAX_LINES]))).lines) == MAX_LINES
    # Counted across export types.
    split = gstr1(
        exports=[
            {"exp_typ": "WPAY", "inv": many[:600]},
            {"exp_typ": "WOPAY", "inv": many[600:]},
        ]
    )
    with pytest.raises(TaxReturnFormatError):
        parse_gstr1(dump(split))


def test_no_exports_is_zero_lines() -> None:
    for body in (gstr1(), gstr1(exports=[]), {"gstin": GSTIN, "fp": "042026", "exp": None}):
        parsed = parse_gstr1(dump(body))
        assert parsed.lines == ()
    assert parse_gstr1(dump(gstr1(fp="042026"))).header.period == "2026-04"


HOSTILE = ["1e1000000", "-1e1000000", "NaN", "Infinity", "-Infinity", "1.5", "1e-1000000"]


@pytest.mark.parametrize("field", ["sbnum", "inum", "sbpcode"])
@pytest.mark.parametrize("number", HOSTILE, ids=HOSTILE)
def test_hostile_numbers_are_bad_values_fast(field: str, number: str) -> None:
    """A number where the portal writes a reference is refused before it is converted: a huge
    exponent must not build a huge integer (it would block the event loop)."""
    inv = {"inum": "EXP/1", "idt": "05-11-2026", "sbpcode": "INMUN1", "sbnum": "7801234"}
    inv[field] = "@@"
    raw = json.dumps(gstr1(inv)).replace('"@@"', number)
    started = time.monotonic()
    with pytest.raises(TaxReturnFormatError) as err:
        parse_gstr1(raw.encode())
    assert time.monotonic() - started < 1
    assert err.value.code == "bad_value"


@pytest.mark.parametrize("number", HOSTILE[:4], ids=HOSTILE[:4])
def test_hostile_amounts_are_refused_fast(number: str) -> None:
    raw = dump(gstr1(invoice(val="@@"))).decode().replace('"@@"', number)
    started = time.monotonic()
    with pytest.raises(TaxReturnFormatError) as err:
        parse_gstr1(raw.encode())
    assert time.monotonic() - started < 1
    assert err.value.code in ("bad_amount", "bad_value")
