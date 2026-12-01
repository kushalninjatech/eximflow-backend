"""Document arithmetic: line and invoice totals, weights, VGM, currency consistency."""

from __future__ import annotations

import random
from decimal import Decimal

import pytest

from app.validators.arithmetic import (
    InvoiceCharges,
    check_currency_consistency,
    check_gross_net,
    check_invoice_total,
    check_line_total,
    check_packages_net_weight,
    check_vgm,
    expected_invoice_total,
    round_money,
)
from app.validators.codes import ValidationCode
from app.validators.units import Quantity

RNG = random.Random(600)


def kg(v: str) -> Quantity:
    return Quantity(Decimal(v), "KGM")


@pytest.mark.parametrize(
    ("qty", "price", "total", "cur"),
    [
        ("10", "2.50", "25.00", "USD"),
        ("3", "0.333", "1.00", "USD"),
        ("1.5", "1001", "1501.50", "EUR"),
        ("7", "1234", "8638", "JPY"),
        ("2", "1.2345", "2.469", "KWD"),
        ("0", "99.99", "0", "USD"),
        ("1000", "0.005", "5.00", "USD"),
    ],
)
def test_line_totals(qty: str, price: str, total: str, cur: str) -> None:
    r = check_line_total(Decimal(qty), Decimal(price), Decimal(total), currency=cur)
    assert r.ok, r.message


@pytest.mark.parametrize("seed", range(150))
def test_random_line_totals_round_half_up(seed: int) -> None:
    rng = random.Random(seed)
    qty = Decimal(rng.randint(1, 50000)) / Decimal(rng.choice([1, 10, 100]))
    price = Decimal(rng.randint(1, 10**6)) / Decimal(10 ** rng.randint(0, 4))
    expected = round_money(qty * price, "USD")
    assert check_line_total(qty, price, expected, currency="USD").ok
    assert not check_line_total(qty, price, expected + Decimal("0.02"), currency="USD").ok


def test_line_total_mismatch_message() -> None:
    r = check_line_total(Decimal(10), Decimal("2.5"), Decimal("26"), currency="USD")
    assert r.code is ValidationCode.LINE_TOTAL_MISMATCH
    assert r.value == Decimal("25.00")
    assert r.message == "Line total 26 should be 25.00 (10 x 2.5)."


def test_line_total_tolerance() -> None:
    assert check_line_total(Decimal(3), Decimal("0.3333"), Decimal("1.00")).ok
    assert not check_line_total(Decimal(3), Decimal("0.3333"), Decimal("1.02")).ok
    assert check_line_total(
        Decimal(3), Decimal("0.3333"), Decimal("1.05"), tolerance=Decimal("0.05")
    ).ok


def test_round_half_up() -> None:
    assert round_money(Decimal("0.125"), "USD") == Decimal("0.13")
    assert round_money(Decimal("0.5"), "JPY") == Decimal("1")
    assert round_money(Decimal("1.0005"), "KWD") == Decimal("1.001")
    assert round_money(Decimal("1.005"), None) == Decimal("1.01")
    assert round_money(Decimal("1.005"), "XAU") == Decimal("1.01")


def test_negative_inputs() -> None:
    r = check_line_total(Decimal(-1), Decimal(2), Decimal(-2))
    assert r.code is ValidationCode.NEGATIVE


@pytest.mark.parametrize("bad", [{"quantity": 1.0}, {"unit_price": 2.5}, {"stated_total": 2.5}])
def test_floats_refused(bad: dict[str, float]) -> None:
    args: dict[str, object] = {
        "quantity": Decimal(1),
        "unit_price": Decimal(2),
        "stated_total": Decimal(2),
    }
    args.update(bad)
    with pytest.raises(TypeError, match="Decimal"):
        check_line_total(**args)  # type: ignore[arg-type]


LINES = [Decimal("1000.00"), Decimal("250.50"), Decimal("49.50")]


@pytest.mark.parametrize(
    ("term", "charges", "total"),
    [
        ("FOB", InvoiceCharges(), "1300.00"),
        ("CFR", InvoiceCharges(freight=Decimal("200")), "1500.00"),
        ("CIF", InvoiceCharges(freight=Decimal("200"), insurance=Decimal("15.60")), "1515.60"),
        ("CIP", InvoiceCharges(freight=Decimal("200"), insurance=Decimal("15.60")), "1515.60"),
        ("DAP", InvoiceCharges(freight=Decimal("200"), other=Decimal("35")), "1535.00"),
        ("EXW", InvoiceCharges(discount=Decimal("100")), "1200.00"),
        (None, InvoiceCharges(freight=Decimal("1")), "1301.00"),
    ],
)
def test_invoice_totals(term: str | None, charges: InvoiceCharges, total: str) -> None:
    r = check_invoice_total(LINES, Decimal(total), incoterm=term, charges=charges, currency="USD")
    assert r.ok, r.message
    assert not r.warnings
    assert r.value == Decimal(total)


def test_invoice_total_mismatch() -> None:
    r = check_invoice_total(LINES, Decimal("1350.00"), incoterm="FOB")
    assert r.code is ValidationCode.INVOICE_TOTAL_MISMATCH
    assert r.message == "Invoice total 1350.00 should be 1300.00."


@pytest.mark.parametrize("term", ["EXW", "FCA", "FAS", "FOB", "fob "])
def test_freight_on_f_terms_warns(term: str) -> None:
    r = check_invoice_total(
        LINES, Decimal("1400"), incoterm=term, charges=InvoiceCharges(freight=Decimal(100))
    )
    assert r.ok
    assert r.warnings[0].code is ValidationCode.FREIGHT_NOT_EXPECTED


@pytest.mark.parametrize("term", ["CFR", "CPT", "DAP", "FOB"])
def test_insurance_without_insurance_term_warns(term: str) -> None:
    r = check_invoice_total(
        LINES, Decimal("1310"), incoterm=term, charges=InvoiceCharges(insurance=Decimal(10))
    )
    assert ValidationCode.INSURANCE_NOT_EXPECTED in r.codes


def test_expected_invoice_total_refuses_floats() -> None:
    with pytest.raises(TypeError):
        expected_invoice_total([Decimal(1), 2.0])  # type: ignore[list-item]
    with pytest.raises(TypeError):
        expected_invoice_total([Decimal(1)], InvoiceCharges(freight=1.0))  # type: ignore[arg-type]


@pytest.mark.parametrize(
    ("gross", "net", "ok"),
    [
        (kg("1000"), kg("950"), True),
        (kg("950"), kg("950"), True),
        (kg("949.99"), kg("950"), False),
        (Quantity(Decimal("2.2"), "MT"), kg("2100"), True),
        (Quantity(Decimal("2204.62"), "LBS"), kg("1000"), False),
        (Quantity(Decimal("2204.63"), "LBS"), kg("1000"), True),
    ],
)
def test_gross_vs_net(gross: Quantity, net: Quantity, ok: bool) -> None:
    r = check_gross_net(gross, net)
    assert r.ok is ok
    if not ok:
        assert r.code is ValidationCode.GROSS_BELOW_NET


def test_weights_must_be_mass() -> None:
    with pytest.raises(ValueError, match="mass"):
        check_gross_net(Quantity(Decimal(1), "MTQ"), kg("1"))


@pytest.mark.parametrize(
    ("packages", "unit_w", "stated", "ok"),
    [
        ("100", kg("25"), kg("2500"), True),
        ("100", kg("25"), kg("2512"), True),  # within 0.5 %
        ("100", kg("25"), kg("2513"), False),
        ("100", kg("25"), kg("2487.5"), True),
        ("100", kg("25"), kg("2487"), False),
        ("40", Quantity(Decimal("55.1156"), "LB"), kg("1000"), True),
        ("20", kg("50"), Quantity(Decimal(1), "MT"), True),
    ],
)
def test_packages_times_unit_weight(
    packages: str, unit_w: Quantity, stated: Quantity, ok: bool
) -> None:
    r = check_packages_net_weight(Decimal(packages), unit_w, stated)
    assert r.ok is ok
    if not ok:
        assert r.code is ValidationCode.NET_WEIGHT_MISMATCH


def test_packages_absolute_tolerance() -> None:
    assert check_packages_net_weight(Decimal(2), kg("1"), kg("2.4"), tolerance_kg=Decimal("0.5")).ok
    assert not check_packages_net_weight(
        Decimal(2), kg("1"), kg("2.6"), tolerance_kg=Decimal("0.5")
    ).ok
    assert check_packages_net_weight(Decimal(2), kg("1"), kg("2.6"), tolerance_pct=Decimal(50)).ok


def test_net_weight_message() -> None:
    r = check_packages_net_weight(Decimal(10), kg("5"), kg("60"))
    assert r.message == "Net weight 60 KGM doesn't match 10 packages x 5 KGM = 50 KGM."


@pytest.mark.parametrize(
    ("vgm", "cargo", "tare", "ok"),
    [
        (kg("24000"), kg("21800"), kg("2200"), True),
        (kg("24100"), kg("21800"), kg("2200"), True),
        (kg("23999"), kg("21800"), kg("2200"), False),
        (Quantity(Decimal(24), "MT"), kg("21800"), kg("2200"), True),
        (Quantity(Decimal("52910"), "LB"), kg("21800"), kg("2200"), False),
    ],
)
def test_vgm(vgm: Quantity, cargo: Quantity, tare: Quantity, ok: bool) -> None:
    r = check_vgm(vgm, cargo, tare)
    assert r.ok is ok
    assert r.value == Decimal(24000)
    if not ok:
        assert r.code is ValidationCode.VGM_TOO_LOW


def test_vgm_tolerance() -> None:
    assert check_vgm(kg("23950"), kg("21800"), kg("2200"), tolerance_kg=Decimal(50)).ok


@pytest.mark.parametrize(
    ("docs", "ok", "value"),
    [
        ({"invoice": "USD", "packing_list": "usd", "lc": " USD"}, True, "USD"),
        ({"invoice": "USD"}, True, "USD"),
        ({}, True, None),
        ({"invoice": "USD", "lc": ""}, True, "USD"),
        ({"invoice": "USD", "lc": "EUR"}, False, None),
    ],
)
def test_currency_consistency(docs: dict[str, str], ok: bool, value: str | None) -> None:
    r = check_currency_consistency(docs)
    assert r.ok is ok
    if ok:
        assert r.value == value
    else:
        assert r.message == "Documents use different currencies: invoice USD, lc EUR."
