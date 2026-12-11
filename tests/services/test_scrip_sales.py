"""Scrip sales (#868): payment status, discount and the register report, as pure rules."""

from __future__ import annotations

from datetime import date
from decimal import Decimal

from app.models.scrip import ScripSalePaymentStatus as S
from app.repositories.scrip import SaleTotalsRow, ScripTotalsRow
from app.services import scrip_sales

D = Decimal


def test_status_discount_and_summary_rules() -> None:
    f = scrip_sales.sale_payment_status
    assert f(D(100), D(0), tracked=True) is S.UNPAID
    assert f(D(100), D(40), tracked=True) is S.PART_PAID
    assert f(D(100), D(100), tracked=True) is S.PAID
    assert f(D(0), D(0), tracked=True) is S.PAID
    assert f(D(100), D(0), tracked=False) is S.NOT_TRACKED
    # A not-tracked sale that gets a receipt becomes tracked: the amounts decide.
    assert f(D(100), D(30), tracked=True) is S.PART_PAID
    assert scrip_sales.outstanding(D(100), D(30), S.PART_PAID) == D(70)
    assert scrip_sales.outstanding(D(100), D(0), S.NOT_TRACKED) is None

    assert str(scrip_sales.discount_pct(D(3), D(2))) == "33.33"
    assert str(scrip_sales.discount_pct(D(3), D(1))) == "66.67"
    assert str(scrip_sales.discount_pct(D(100), D(100))) == "0.00"
    assert scrip_sales.days_overdue(S.UNPAID, date(2026, 11, 25), date(2026, 12, 1)) == 6
    assert scrip_sales.days_overdue(S.PAID, date(2026, 11, 25), date(2026, 12, 1)) is None
    assert scrip_sales.days_overdue(S.UNPAID, date(2026, 12, 5), date(2026, 12, 1)) is None

    scrips = [
        ScripTotalsRow("RODTEP", "USD", 1, D(10), D(0), D(0), D(0), D(10)),
        ScripTotalsRow("RODTEP", "INR", 2, D(225000), D(40000), D(160000), D(0), D(25000)),
        ScripTotalsRow("ROSCTL", "INR", 1, D(5), D(0), D(0), D(5), D(0)),
    ]
    sales = [
        SaleTotalsRow("RODTEP", "INR", 2, D(160000), D(156400), D(96400), 2),
    ]
    lines = scrip_sales.summary_lines(scrips, sales, {("RODTEP", "INR"): D(60000)}, str)
    assert [(x.programme_code, x.currency) for x in lines] == [
        ("RODTEP", "INR"),
        ("RODTEP", "USD"),
        ("ROSCTL", "INR"),
    ]
    inr = lines[0]
    assert (inr.discount, str(inr.average_discount_pct)) == (D(3600), "2.25")
    assert (inr.received, inr.outstanding, inr.open_sales_count) == (D(60000), D(96400), 2)
    for line in lines:
        assert line.issued == line.used + line.sold + line.lapsed + line.balance
    assert lines[1].average_discount_pct is None
    assert lines[2].sales_count == 0
