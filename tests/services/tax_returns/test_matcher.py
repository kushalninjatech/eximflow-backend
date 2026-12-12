"""The refund pre-check matcher (#864): pairing, field comparison and statuses. Pure; synthetic
values from the ticket's §7 example."""

from __future__ import annotations

import dataclasses
import uuid
from datetime import date
from decimal import Decimal
from typing import Any

import pytest

from app.packs.in_.gstr1 import IN_GSTR1
from app.packs.tax_returns import TaxReturnField
from app.schemas.tax_returns import TaxReturnLineRead, TaxReturnMatchStatus
from app.services.tax_returns.matcher import ClaimCandidate, match

M, X, MISSING, EXTRA = (
    TaxReturnMatchStatus.MATCHED,
    TaxReturnMatchStatus.MISMATCH,
    TaxReturnMatchStatus.MISSING_FROM_RETURN,
    TaxReturnMatchStatus.NOT_IN_RECORDS,
)


def claim(**kw: Any) -> ClaimCandidate:
    values: dict[str, Any] = {
        "claim_id": uuid.uuid4(),
        "declaration_id": uuid.uuid4(),
        "shipment_id": uuid.uuid4(),
        "invoice_id": uuid.uuid4(),
        "declaration_number": "7801234",
        "declaration_date": date(2026, 11, 7),
        "port_code": "INMUN1",
        "tax_paid": True,
        "tax_amount": Decimal("180000.00"),
        "invoice_number": "EXP-26-27-041",
        "invoice_date": date(2026, 11, 5),
        **kw,
    }
    return ClaimCandidate(**values)


def line(line_no: int = 1, **kw: Any) -> TaxReturnLineRead:
    values: dict[str, Any] = {
        "id": uuid.uuid4(),
        "line_no": line_no,
        "tax_paid": True,
        "invoice_number": "EXP/26-27/041",
        "invoice_date": date(2026, 11, 5),
        "currency": "INR",
        "invoice_value": Decimal("1050000"),
        "taxable_value": Decimal("1000000"),
        "tax_amount": Decimal("180000"),
        "cess_amount": Decimal(0),
        "port_code": "INMUN1",
        "declaration_number": "7801234",
        "declaration_date": date(2026, 11, 7),
        **kw,
    }
    return TaxReturnLineRead(**values)


def test_all_fields_match() -> None:
    c, ln = claim(), line()
    rows, counts = match(IN_GSTR1, [c], [ln])
    [row] = rows
    assert row.status is M
    assert row.diffs == []
    assert (row.claim_id, row.declaration_id, row.line) == (c.claim_id, c.declaration_id, ln)
    assert (row.declaration_number, row.invoice_number) == ("7801234", "EXP-26-27-041")
    assert (counts.matched, counts.mismatch, counts.missing_from_return, counts.not_in_records) == (
        1,
        0,
        0,
        0,
    )
    # Punctuation, case and spaces don't make a difference.
    [row], _ = match(IN_GSTR1, [claim(port_code="inmun1 ")], [line(declaration_number="78-01234")])
    assert row.status is M


# The line's value that differs from ours, the strings shown and the refund error.
CASES: dict[TaxReturnField, tuple[dict[str, Any], str | None, str | None, str | None]] = {
    TaxReturnField.DECLARATION_NUMBER: (
        {"declaration_number": "7801299"},
        "7801299",
        "7801234",
        "SB001",
    ),
    TaxReturnField.DECLARATION_DATE: (
        {"declaration_date": date(2026, 11, 8)},
        "2026-11-08",
        "2026-11-07",
        None,
    ),
    TaxReturnField.PORT_CODE: ({"port_code": "INNSA1"}, "INNSA1", "INMUN1", None),
    TaxReturnField.INVOICE_NUMBER: (
        {"invoice_number": "EXP/26-27/14"},
        "EXP/26-27/14",
        "EXP-26-27-041",
        "SB005",
    ),
    TaxReturnField.INVOICE_DATE: (
        {"invoice_date": None},
        None,
        "2026-11-05",
        None,
    ),
    TaxReturnField.TAX_AMOUNT: (
        {"tax_amount": Decimal("180002.00")},
        "180002.00",
        "180000.00",
        None,
    ),
    TaxReturnField.TAX_PAID: ({"tax_paid": False}, "false", "true", None),
}


@pytest.mark.parametrize("field", list(TaxReturnField), ids=[f.value for f in TaxReturnField])
def test_each_field_mismatch(field: TaxReturnField) -> None:
    change, theirs, ours, error = CASES[field]
    [row], counts = match(IN_GSTR1, [claim()], [line(**change)])
    assert row.status is X
    assert counts.mismatch == 1
    [diff] = row.diffs
    assert diff.field is field
    assert (diff.return_value, diff.our_value, diff.refund_error) == (theirs, ours, error)
    assert diff.fix == IN_GSTR1.hint(field).fix


def test_igst_within_tolerance_matches() -> None:
    for amount, status in (
        (Decimal("180000.80"), M),
        (Decimal("179999.00"), M),
        (Decimal("180001.01"), X),
        (Decimal("180002.00"), X),
    ):
        [row], _ = match(IN_GSTR1, [claim()], [line(tax_amount=amount)])
        assert row.status is status, amount
    # No IGST in the return against an IGST amount on our bill is a difference.
    [row], _ = match(IN_GSTR1, [claim()], [line(tax_amount=None)])
    assert [d.field for d in row.diffs] == [TaxReturnField.TAX_AMOUNT]
    assert row.diffs[0].return_value is None


def test_pairs_by_invoice_when_sb_missing() -> None:
    c = claim()
    by_invoice = line(2, declaration_number=None, declaration_date=None, port_code=None)
    other = line(1, invoice_number="EXP/99", declaration_number="7000001")
    rows, counts = match(IN_GSTR1, [c], [other, by_invoice])
    mine = next(r for r in rows if r.claim_id == c.claim_id)
    assert mine.line == by_invoice
    assert mine.status is X
    assert {d.field for d in mine.diffs} == {
        TaxReturnField.DECLARATION_NUMBER,
        TaxReturnField.DECLARATION_DATE,
        TaxReturnField.PORT_CODE,
    }
    assert counts.not_in_records == 1
    # The shipping bill number wins over an earlier line with the same invoice number, and ties
    # go to the lowest line number.
    first, second = line(3), line(4)
    sb_line = line(5, invoice_number="EXP/OTHER")
    a = claim(invoice_number="EXP/OTHER")  # pairs by SB number with line 3 (lowest of 3, 4, 5)
    rows, counts = match(IN_GSTR1, [a], [sb_line, second, first])
    assert next(r for r in rows if r.claim_id == a.claim_id).line == first
    assert counts.not_in_records == 2
    # Each line pairs at most once: the second claim with the same SB falls back to its invoice.
    b = claim(invoice_number="EXP/OTHER", declaration_number="7801234")
    c2 = claim()
    rows, _ = match(IN_GSTR1, [c2, b], [line(1), line(2, invoice_number="EXP/OTHER")])
    lines = {r.claim_id: r.line.line_no for r in rows if r.line is not None}
    assert lines == {c2.claim_id: 1, b.claim_id: 2}


def test_wopay_line_against_igst_paid_bill() -> None:
    [row], _ = match(IN_GSTR1, [claim()], [line(tax_paid=False)])
    assert row.status is X
    [diff] = row.diffs
    assert (diff.field, diff.return_value, diff.our_value) == (
        TaxReturnField.TAX_PAID,
        "false",
        "true",
    )


def test_unpaired_both_sides() -> None:
    a = claim()
    b = claim(
        declaration_number="7805555",
        declaration_date=date(2026, 11, 12),
        port_code="INNSA1",
        invoice_number="EXP/26-27/043",
        invoice_date=date(2026, 11, 10),
        tax_amount=Decimal("54000.00"),
    )
    extra = line(
        2,
        invoice_number="EXP/26-27/044",
        declaration_number="7809999",
        port_code="INNSA1",
        tax_amount=Decimal("72000"),
    )
    no_refund = line(
        3, invoice_number="EXP/26-27/045", declaration_number="7808888", tax_paid=False
    )
    mismatched = claim(declaration_number="7807777", invoice_number="EXP/77")
    bad = line(4, invoice_number="EXP/77", declaration_number="7807777", port_code="INMAA1")
    rows, counts = match(IN_GSTR1, [a, b, mismatched], [line(1), extra, no_refund, bad])
    assert [(r.status, r.declaration_number) for r in rows] == [
        (X, "7807777"),
        (MISSING, "7805555"),
        (EXTRA, "7809999"),
        (M, "7801234"),
    ]
    missing = rows[1]
    assert (missing.claim_id, missing.line, missing.diffs) == (b.claim_id, None, [])
    not_ours = rows[2]
    assert (not_ours.claim_id, not_ours.invoice_number) == (None, "EXP/26-27/044")
    assert not_ours.line == extra
    assert (counts.matched, counts.mismatch, counts.missing_from_return, counts.not_in_records) == (
        1,
        1,
        1,
        1,
    )
    # Nothing on either side.
    assert match(IN_GSTR1, [], [])[0] == []


def test_unknown_our_value_is_not_a_diff() -> None:
    unknown = claim(
        declaration_date=None,
        port_code=None,
        tax_paid=None,
        tax_amount=None,
        invoice_number=None,
        invoice_date=None,
    )
    [row], _ = match(
        IN_GSTR1,
        [unknown],
        [line(port_code="INNSA1", tax_paid=False, tax_amount=None, invoice_number="EXP/X")],
    )
    assert row.status is M
    assert row.invoice_number == "EXP/X"  # the line's, as ours is unknown
    assert dataclasses.replace(unknown, invoice_number="EXP/X").invoice_number == "EXP/X"
