"""Supplier bill matching (ADR 0141 §2): 2-way and 3-way, cumulative quantities, exact price
comparison, tolerances at their boundaries, charges and the supplier's stated total."""

from __future__ import annotations

import uuid
from decimal import Decimal

import pytest

from app.core.buying_constants import MatchIssueCode, MatchStatus, MatchType
from app.services.buying.matching import (
    BillLineFacts,
    ChargesFacts,
    OrderLineFacts,
    Severity,
    Tolerances,
    match_bill,
)

D = Decimal
PO_LINE = uuid.UUID(int=1)
PO_LINE_2 = uuid.UUID(int=2)


def order(
    ordered: str = "1000",
    accepted: str = "1000",
    price: str | None = "2.50",
    elsewhere: str = "0",
    po_line: uuid.UUID = PO_LINE,
) -> OrderLineFacts:
    return OrderLineFacts(
        po_line_id=po_line,
        line_no=1,
        unit="KGM",
        ordered=D(ordered),
        accepted=D(accepted),
        net_unit_price=D(price) if price is not None else None,
        billed_elsewhere=D(elsewhere),
    )


def bill_line(
    qty: str | None, amount: str, *, line_no: int = 1, po_line: uuid.UUID = PO_LINE
) -> BillLineFacts:
    return BillLineFacts(
        line_no=line_no,
        po_line_id=po_line,
        quantity=D(qty) if qty is not None else None,
        line_amount=D(amount),
        unit="KGM",
    )


def run(
    lines: list[BillLineFacts],
    orders: list[OrderLineFacts],
    *,
    match_type: MatchType = MatchType.THREE_WAY,
    tol: Tolerances | None = None,
    charges: ChargesFacts | None = None,
    stated: str | None = None,
    computed: str = "0",
    currency: str = "USD",
):  # type: ignore[no-untyped-def]
    return match_bill(
        match_type=match_type,
        currency=currency,
        lines=lines,
        order_lines={o.po_line_id: o for o in orders},
        charges=charges or ChargesFacts(),
        computed_total=D(computed),
        stated_total=D(stated) if stated is not None else None,
        tolerances=tol or Tolerances(),
    )


def codes(result) -> set[tuple[str, str]]:  # type: ignore[no-untyped-def]
    every = [i for ln in result.lines for i in ln.issues] + list(result.issues)
    return {(i.code.value, i.severity.value) for i in every}


def test_exact_three_way_match() -> None:
    result = run([bill_line("1000", "2500.00")], [order()])
    assert result.status is MatchStatus.MATCHED
    assert result.lines[0].expected_amount == D("2500.00")
    assert result.lines[0].variance == D(0)
    assert codes(result) == set()


def test_partial_bill_of_a_partial_receipt_matches() -> None:
    result = run([bill_line("400", "1000.00")], [order(accepted="400")])
    assert result.status is MatchStatus.MATCHED


@pytest.mark.parametrize(
    ("amount", "price_pct", "status", "issue"),
    [
        ("2500.00", "0", MatchStatus.MATCHED, None),
        ("2500.01", "0", MatchStatus.MISMATCH, ("price_over", "mismatch")),
        # 2% of 2500 = 50: exactly at the boundary is within tolerance.
        ("2550.00", "2", MatchStatus.WITHIN_TOLERANCE, ("price_over", "within_tolerance")),
        ("2550.01", "2", MatchStatus.MISMATCH, ("price_over", "mismatch")),
        # Billed below the order's price: noted only.
        ("2400.00", "0", MatchStatus.MATCHED, ("price_under", "info")),
    ],
)
def test_price_against_the_order(
    amount: str, price_pct: str, status: MatchStatus, issue: tuple[str, str] | None
) -> None:
    result = run([bill_line("1000", amount)], [order()], tol=Tolerances(price_pct=D(price_pct)))
    assert result.status is status
    assert codes(result) == ({issue} if issue else set())


def test_price_is_compared_after_rounding_once() -> None:
    # 333.3333 kg at 1.0000/kg is 333.3333 exact; rounded once to 333.33 USD.
    result = run([bill_line("333.3333", "333.33")], [order(price="1", accepted="1000")])
    assert result.status is MatchStatus.MATCHED
    assert result.lines[0].expected_amount == D("333.33")


def test_price_in_a_zero_decimal_currency() -> None:
    result = run([bill_line("3", "1001")], [order(price="333.5")], currency="JPY")
    # 3 x 333.5 = 1000.5 -> 1001 JPY (half up).
    assert result.status is MatchStatus.MATCHED


@pytest.mark.parametrize(
    ("qty", "accepted", "qty_pct", "status", "issues"),
    [
        ("1000", "1000", "0", MatchStatus.MATCHED, set()),
        ("600", "500", "0", MatchStatus.MISMATCH, {("qty_over_received", "mismatch")}),
        (
            "510",
            "500",
            "2",
            MatchStatus.WITHIN_TOLERANCE,
            {("qty_over_received", "within_tolerance")},
        ),
        ("511", "500", "2", MatchStatus.MISMATCH, {("qty_over_received", "mismatch")}),
        ("100", "0", "5", MatchStatus.MISMATCH, {("not_received", "mismatch")}),
    ],
)
def test_three_way_quantity_against_accepted(
    qty: str, accepted: str, qty_pct: str, status: MatchStatus, issues: set[tuple[str, str]]
) -> None:
    amount = format(D(qty) * D("2.5"), "f")
    result = run(
        [bill_line(qty, amount)],
        [order(accepted=accepted)],
        tol=Tolerances(quantity_pct=D(qty_pct)),
    )
    assert result.status is status
    assert codes(result) == issues


def test_two_way_ignores_receipts_but_not_the_order() -> None:
    nothing_received = run(
        [bill_line("1000", "2500.00")], [order(accepted="0")], match_type=MatchType.TWO_WAY
    )
    assert nothing_received.status is MatchStatus.MATCHED
    over = run([bill_line("1001", "2502.50")], [order(accepted="0")], match_type=MatchType.TWO_WAY)
    assert codes(over) == {("qty_over_ordered", "mismatch")}


def test_quantity_is_cumulative_over_other_bills() -> None:
    # 700 billed already; 400 more is 1100 against 1000 ordered and accepted.
    result = run([bill_line("400", "1000.00")], [order(elsewhere="700")])
    assert codes(result) == {("qty_over_ordered", "mismatch"), ("qty_over_received", "mismatch")}
    issue = next(i for i in result.lines[0].issues if i.code is MatchIssueCode.QTY_OVER_ORDERED)
    assert issue.detail == {"billed": "1100", "unit": "KGM", "ordered": "1000"}


def test_two_lines_of_one_order_line_add_up() -> None:
    result = run(
        [bill_line("600", "1500.00", line_no=1), bill_line("500", "1250.00", line_no=2)],
        [order()],
    )
    # Both lines carry the cumulative finding of their order line.
    assert [ln.status for ln in result.lines] == [MatchStatus.MISMATCH, MatchStatus.MISMATCH]


def test_one_bad_line_makes_the_bill_a_mismatch() -> None:
    result = run(
        [
            bill_line("1000", "2500.00", line_no=1),
            bill_line("10", "60.00", line_no=2, po_line=PO_LINE_2),
        ],
        [order(), order(ordered="10", accepted="10", price="5", po_line=PO_LINE_2)],
    )
    assert [ln.status for ln in result.lines] == [MatchStatus.MATCHED, MatchStatus.MISMATCH]
    assert result.status is MatchStatus.MISMATCH


def test_units_that_dont_convert_are_a_mismatch_without_price_checks() -> None:
    result = run([bill_line(None, "2500.00")], [order()])
    assert codes(result) == {("unit_not_convertible", "mismatch")}
    assert result.lines[0].expected_amount is None


def test_an_order_line_without_a_price_cant_be_matched_on_price() -> None:
    result = run([bill_line("1000", "2500.00")], [order(price=None)])
    assert codes(result) == {("no_price_on_order", "mismatch")}


@pytest.mark.parametrize(
    ("this", "elsewhere", "on_order", "pct", "issue"),
    [
        ("0", "0", "0", "0", None),
        ("150", "0", "150", "0", None),
        ("100", "100", "150", "0", ("charges_over", "mismatch")),
        ("155", "0", "150", "5", ("charges_over", "within_tolerance")),
        ("158", "0", "150", "5", ("charges_over", "mismatch")),
        # An EXW/FOB order carries no freight: any charge is for a person to check.
        ("10", "0", "0", "50", ("charges_over", "mismatch")),
    ],
)
def test_charges_against_the_order(
    this: str, elsewhere: str, on_order: str, pct: str, issue: tuple[str, str] | None
) -> None:
    result = run(
        [bill_line("1000", "2500.00")],
        [order()],
        charges=ChargesFacts(this_bill=D(this), elsewhere=D(elsewhere), on_order=D(on_order)),
        tol=Tolerances(amount_pct=D(pct)),
    )
    assert codes(result) == ({issue} if issue else set())
    assert all(i.code is MatchIssueCode.CHARGES_OVER for i in result.issues)


@pytest.mark.parametrize(
    ("stated", "computed", "flagged"),
    [(None, "2500.00", False), ("2500.00", "2500.00", False), ("2500.01", "2500.00", True)],
)
def test_the_suppliers_stated_total_must_equal_ours(
    stated: str | None, computed: str, flagged: bool
) -> None:
    result = run([bill_line("1000", "2500.00")], [order()], stated=stated, computed=computed)
    assert (("stated_total_differs", "mismatch") in codes(result)) is flagged


def test_issue_json_shape() -> None:
    result = run([bill_line("1000", "2600.00")], [order()])
    [issue] = result.lines[0].issues
    assert issue.severity is Severity.MISMATCH
    assert issue.as_json() == {
        "code": "price_over",
        "severity": "mismatch",
        "expected": "2500.00",
        "billed": "2600.00",
        "variance": "100.00",
    }
