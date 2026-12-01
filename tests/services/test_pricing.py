"""Quotation arithmetic (M8 acceptance: "quotation arithmetic exact").

Written before `app/services/pricing.py`. Covers line totals, discounts, freight and insurance per
Incoterm, insurance on 110% of CIF, minor-unit rounding, currency consistency, margins, and
property-style checks that totals always equal the sum of their printed parts with no floats.
"""

from __future__ import annotations

import random
from collections.abc import Callable
from decimal import Decimal

import pytest

from app.core.order_constants import IncotermCode
from app.services.pricing import (
    FREIGHT_INCLUDED,
    INSURANCE_REQUIRED,
    ChargeRule,
    IncompletePricingError,
    LineInput,
    PricingError,
    QuoteInput,
    QuoteResult,
    advance_amount,
    charge_rules,
    price,
    round_money,
)

D = Decimal


def line(qty: str, unit_price: str | None, **kw: object) -> LineInput:
    return LineInput(
        quantity=D(qty), unit_price=None if unit_price is None else D(unit_price), **kw
    )  # type: ignore[arg-type]


def quote(
    incoterm: IncotermCode | None = IncotermCode.FOB,
    currency: str = "USD",
    lines: tuple[LineInput, ...] | None = None,
    **kw: object,
) -> QuoteInput:
    return QuoteInput(
        currency=currency,
        incoterm=incoterm,
        lines=lines if lines is not None else (line("1000", "1.2345"),),
        **kw,  # type: ignore[arg-type]
    )


def charges_for(incoterm: IncotermCode) -> dict[str, object]:
    """Freight and insurance a valid quotation under `incoterm` carries."""
    out: dict[str, object] = {}
    if incoterm in FREIGHT_INCLUDED:
        out["freight"] = D("850")
    if incoterm in INSURANCE_REQUIRED:
        out["insurance_rate_pct"] = D("0.15")
    return out


# ---------------------------------------------------------------- line totals


def test_line_total_is_quantity_times_price_rounded_once() -> None:
    r = price(quote(lines=(line("1000", "1.2345"),)))
    assert r.lines[0].gross == D("1234.50")
    assert r.lines[0].discount == D("0.00")
    assert r.lines[0].net == D("1234.50")
    assert r.subtotal == D("1234.50")
    assert r.total == D("1234.50")


def test_unit_price_is_never_rounded_to_minor_units() -> None:
    # 3 x 0.3333 = 0.9999 -> 1.00; rounding the price to cents first would give 0.99.
    r = price(quote(lines=(line("3", "0.3333"),)))
    assert r.lines[0].gross == D("1.00")


def test_line_discount() -> None:
    r = price(quote(lines=(line("10", "99.99", discount_pct=D("12.5")),)))
    assert r.lines[0].gross == D("999.90")
    assert r.lines[0].discount == D("124.99")  # 124.9875
    assert r.lines[0].net == D("874.91")
    assert r.lines[0].net == r.lines[0].gross - r.lines[0].discount


def test_half_up_rounding_for_documents() -> None:
    assert price(quote(lines=(line("1", "0.125"),))).total == D("0.13")
    assert price(quote(lines=(line("1", "0.135"),))).total == D("0.14")
    assert round_money(D("2.5"), "JPY") == D("3")
    assert round_money(D("-2.5"), "JPY") == D("-3")


@pytest.mark.parametrize(
    ("currency", "expected"),
    [("USD", D("1234.57")), ("EUR", D("1234.57")), ("JPY", D("1235")), ("KWD", D("1234.568"))],
)
def test_rounding_follows_iso_4217_minor_units(currency: str, expected: Decimal) -> None:
    r = price(quote(currency=currency, lines=(line("1", "1234.5675"),)))
    assert r.total == expected
    assert r.total.as_tuple().exponent == expected.as_tuple().exponent
    assert r.minor_units == {"USD": 2, "EUR": 2, "JPY": 0, "KWD": 3}[currency]


def test_unknown_or_non_money_currency_is_rejected() -> None:
    with pytest.raises(PricingError) as e:
        price(quote(currency="ABC"))
    assert e.value.code == "unknown_currency"
    with pytest.raises(PricingError):
        price(quote(currency="XAU"))


# ---------------------------------------------------------------- no floats


@pytest.mark.parametrize(
    "build",
    [
        lambda: LineInput(quantity=1.5, unit_price=D("1")),  # type: ignore[arg-type]
        lambda: LineInput(quantity=D("1"), unit_price=0.1),  # type: ignore[arg-type]
        lambda: LineInput(quantity=D("1"), unit_price=D("1"), discount_pct=5.0),  # type: ignore[arg-type]
        lambda: LineInput(quantity=D("1"), unit_price=D("1"), unit_cost=0.5),  # type: ignore[arg-type]
        lambda: quote(freight=10.0),
        lambda: quote(insurance_rate_pct=0.15),
        lambda: quote(discount_amount=1.0),
    ],
)
def test_floats_are_refused_everywhere(build: Callable[[], object]) -> None:
    with pytest.raises(TypeError, match="float"):
        build()


def test_floats_refused_by_helpers() -> None:
    with pytest.raises(TypeError):
        round_money(1.005, "USD")  # type: ignore[arg-type]
    with pytest.raises(TypeError):
        advance_amount(D("100"), 30.0, "USD")  # type: ignore[arg-type]


def test_non_finite_amounts_are_refused() -> None:
    with pytest.raises(PricingError):
        price(quote(lines=(line("1", "NaN"),)))
    with pytest.raises(PricingError):
        price(quote(lines=(LineInput(quantity=D("Infinity"), unit_price=D("1")),)))


# ---------------------------------------------------------------- validation


@pytest.mark.parametrize(
    ("q", "code"),
    [
        (lambda: quote(lines=()), "no_lines"),
        (lambda: quote(lines=(line("0", "1"),)), "quantity_not_positive"),
        (lambda: quote(lines=(line("-1", "1"),)), "quantity_not_positive"),
        (lambda: quote(lines=(line("1", "-1"),)), "negative_amount"),
        (lambda: quote(lines=(line("1", "1", discount_pct=D("101")),)), "percent_out_of_range"),
        (lambda: quote(lines=(line("1", "1", discount_pct=D("-1")),)), "percent_out_of_range"),
        (lambda: quote(lines=(line("1", "1", unit_cost=D("-1")),)), "negative_amount"),
        (lambda: quote(discount_pct=D("5"), discount_amount=D("1")), "discount_both"),
        (lambda: quote(discount_pct=D("100.01")), "percent_out_of_range"),
        (lambda: quote(discount_amount=D("-1")), "negative_amount"),
        (lambda: quote(discount_amount=D("5000")), "discount_exceeds_subtotal"),
        (lambda: quote(currency="JPY", discount_amount=D("1.5")), "too_precise"),
        (lambda: quote(lines=(line("1", "1", currency="EUR"),)), "currency_mismatch"),
        (
            lambda: quote(lines=(line("1", "1", cost_currency="INR", unit_cost=D("1")),)),
            "currency_mismatch",
        ),
        (
            lambda: quote(
                IncotermCode.CIF, freight=D("10"), insurance=D("1"), insurance_rate_pct=D("0.1")
            ),
            "insurance_both",
        ),
        (
            lambda: quote(IncotermCode.CIF, freight=D("10"), insurance_rate_pct=D("95")),
            "insurance_rate_too_high",
        ),
        (
            lambda: quote(IncotermCode.CIF, freight=D("10"), insurance_rate_pct=D("0")),
            "percent_out_of_range",
        ),
        (
            lambda: quote(
                IncotermCode.CIF,
                freight=D("10"),
                insurance_rate_pct=D("1"),
                insurance_cover_pct=D("99"),
            ),
            "cover_out_of_range",
        ),
        (lambda: quote(IncotermCode.CFR, freight=D("0")), "freight_required"),
        (lambda: quote(IncotermCode.CFR, freight=D("-5")), "negative_amount"),
        (
            lambda: quote(lines=(line("1", "99999999999999"), line("1", "99999999999999"))),
            "amount_too_large",
        ),
    ],
)
def test_invalid_inputs(q: object, code: str) -> None:
    with pytest.raises(PricingError) as e:
        price(q())  # type: ignore[operator]
    assert e.value.code == code
    assert e.value.message  # a display string from app/core/copy.py


# ---------------------------------------------------------------- incoterms


def test_charge_rules_table() -> None:
    assert charge_rules(IncotermCode.FOB) == (ChargeRule.FORBIDDEN, ChargeRule.FORBIDDEN)
    assert charge_rules(IncotermCode.EXW) == (ChargeRule.FORBIDDEN, ChargeRule.FORBIDDEN)
    assert charge_rules(IncotermCode.CFR) == (ChargeRule.REQUIRED, ChargeRule.FORBIDDEN)
    assert charge_rules(IncotermCode.CPT) == (ChargeRule.REQUIRED, ChargeRule.FORBIDDEN)
    assert charge_rules(IncotermCode.CIF) == (ChargeRule.REQUIRED, ChargeRule.REQUIRED)
    assert charge_rules(IncotermCode.CIP) == (ChargeRule.REQUIRED, ChargeRule.REQUIRED)
    assert charge_rules(IncotermCode.DAP) == (ChargeRule.REQUIRED, ChargeRule.OPTIONAL)
    assert charge_rules(IncotermCode.DDP) == (ChargeRule.REQUIRED, ChargeRule.OPTIONAL)
    assert {i for i in IncotermCode if charge_rules(i)[0] is ChargeRule.FORBIDDEN} == {
        IncotermCode.EXW,
        IncotermCode.FCA,
        IncotermCode.FAS,
        IncotermCode.FOB,
    }


def test_no_incoterm_makes_charges_optional() -> None:
    assert charge_rules(None) == (ChargeRule.OPTIONAL, ChargeRule.OPTIONAL)
    assert price(quote(None)).total == D("1234.50")
    r = price(quote(None, freight=D("20"), insurance=D("1")))
    assert r.total == D("1255.50")


@pytest.mark.parametrize(
    "incoterm", [IncotermCode.EXW, IncotermCode.FCA, IncotermCode.FAS, IncotermCode.FOB]
)
def test_f_and_e_terms_must_not_carry_freight_or_insurance(incoterm: IncotermCode) -> None:
    with pytest.raises(PricingError) as e:
        price(quote(incoterm, freight=D("100")))
    assert e.value.code == "freight_not_allowed"
    with pytest.raises(PricingError) as e:
        price(quote(incoterm, insurance=D("10")))
    assert e.value.code == "insurance_not_allowed"
    with pytest.raises(PricingError) as e:
        price(quote(incoterm, insurance_rate_pct=D("0.1")))
    assert e.value.code == "insurance_not_allowed"
    # Zero is the same as absent.
    r = price(quote(incoterm, freight=D("0"), insurance=D("0")))
    assert r.freight == D("0.00")
    assert r.insurance == D("0.00")


@pytest.mark.parametrize("incoterm", [IncotermCode.CFR, IncotermCode.CPT])
def test_cfr_cpt_include_freight_but_not_insurance(incoterm: IncotermCode) -> None:
    r = price(quote(incoterm, freight=D("850")))
    assert r.total == D("1234.50") + D("850.00")
    with pytest.raises(PricingError) as e:
        price(quote(incoterm, freight=D("850"), insurance=D("10")))
    assert e.value.code == "insurance_not_allowed"


@pytest.mark.parametrize("incoterm", [IncotermCode.CIF, IncotermCode.CIP])
def test_cif_cip_must_include_freight_and_insurance(incoterm: IncotermCode) -> None:
    with pytest.raises(IncompletePricingError) as e:
        price(quote(incoterm))
    assert set(e.value.missing) == {"freight", "insurance"}
    with pytest.raises(IncompletePricingError) as e:
        price(quote(incoterm, freight=D("850")))
    assert e.value.missing == ("insurance",)
    r = price(quote(incoterm, freight=D("850"), insurance=D("12.34")))
    assert r.insurance == D("12.34")
    assert r.total == D("1234.50") + D("850") + D("12.34")


@pytest.mark.parametrize("incoterm", [IncotermCode.DAP, IncotermCode.DPU, IncotermCode.DDP])
def test_d_terms_need_freight_and_may_show_insurance(incoterm: IncotermCode) -> None:
    with pytest.raises(IncompletePricingError) as e:
        price(quote(incoterm))
    assert e.value.missing == ("freight",)
    assert price(quote(incoterm, freight=D("100"))).insurance == D("0.00")
    assert price(quote(incoterm, freight=D("100"), insurance=D("5"))).insurance == D("5.00")


def test_insurance_on_110_percent_of_cif_value() -> None:
    # Goods 10,000 + freight 1,000 = CFR 11,000. Rate 0.5% on 110% of CIF:
    # I = 0.005 * 1.1 * (11000 + I)  =>  I = 60.5 / 0.9945 = 60.8346...
    r = price(
        quote(
            IncotermCode.CIF,
            lines=(line("100", "100"),),
            freight=D("1000"),
            insurance_rate_pct=D("0.5"),
        )
    )
    assert r.insurance == D("60.83")
    cif = r.total
    assert cif == D("11060.83")
    # Self-consistent: the premium is the rate on 110% of the CIF value it is part of.
    assert round_money(D("0.005") * D("1.1") * cif, "USD") == r.insurance
    assert r.insured_value == round_money(cif * D("1.1"), "USD")


def test_insurance_cover_is_configurable() -> None:
    base = {"lines": (line("100", "100"),), "freight": D("1000"), "insurance_rate_pct": D("0.5")}
    at_100 = price(quote(IncotermCode.CIF, insurance_cover_pct=D("100"), **base))
    at_120 = price(quote(IncotermCode.CIF, insurance_cover_pct=D("120"), **base))
    at_110 = price(quote(IncotermCode.CIF, **base))
    assert at_100.insurance < at_110.insurance < at_120.insurance
    assert at_100.insurance == D("55.28")  # 55 / 0.995


def test_insurance_is_computed_on_goods_after_discount() -> None:
    r = price(
        quote(
            IncotermCode.CIP,
            lines=(line("100", "100"),),
            discount_pct=D("10"),
            freight=D("1000"),
            insurance_rate_pct=D("0.5"),
        )
    )
    assert r.goods_value == D("9000.00")
    # 0.0055 * (9000 + 1000) / 0.9945 = 55.304...
    assert r.insurance == D("55.30")


# ---------------------------------------------------------------- discounts


def test_header_discount_percent() -> None:
    r = price(quote(lines=(line("3", "33.33"), line("1", "0.01")), discount_pct=D("2.5")))
    assert r.subtotal == D("100.00")
    assert r.discount == D("2.50")
    assert r.goods_value == D("97.50")
    assert r.total == D("97.50")


def test_header_discount_amount() -> None:
    r = price(quote(lines=(line("10", "10"),), discount_amount=D("7.25")))
    assert r.discount == D("7.25")
    assert r.total == D("92.75")


def test_full_discount_is_allowed() -> None:
    r = price(quote(lines=(line("10", "10"),), discount_pct=D("100")))
    assert r.total == D("0.00")
    assert r.margin_pct is None


def test_free_of_charge_line() -> None:
    r = price(quote(lines=(line("1", "0"), line("2", "5"))))
    assert r.lines[0].net == D("0.00")
    assert r.total == D("10.00")


# ---------------------------------------------------------------- incomplete drafts


def test_missing_prices_are_reported_by_line() -> None:
    with pytest.raises(IncompletePricingError) as e:
        price(quote(IncotermCode.CIF, lines=(line("1", "1"), line("2", None), line("3", None))))
    assert e.value.missing == ("price:2", "price:3", "freight", "insurance")
    assert e.value.code == "incomplete"


def test_hard_errors_win_over_missing_values() -> None:
    with pytest.raises(PricingError) as e:
        price(quote(IncotermCode.FOB, lines=(line("1", None),), freight=D("1")))
    assert not isinstance(e.value, IncompletePricingError)
    assert e.value.code == "freight_not_allowed"


# ---------------------------------------------------------------- margin


def test_margin_against_supplier_cost() -> None:
    r = price(
        quote(
            IncotermCode.CFR,
            lines=(
                line("1000", "1.50", unit_cost=D("1.10")),
                line("200", "4.00", unit_cost=D("3.2575")),
            ),
            freight=D("500"),
        )
    )
    assert r.cost_total == D("1100.00") + D("651.50")
    assert r.goods_value == D("2300.00")
    assert r.margin == D("548.50")
    assert r.margin_pct == D("23.85")  # 548.5 / 2300 = 23.847...
    assert r.lines[1].cost == D("651.50")


def test_margin_is_unknown_until_every_line_has_a_cost() -> None:
    r = price(quote(lines=(line("1", "2", unit_cost=D("1")), line("1", "2"))))
    assert r.cost_total is None
    assert r.margin is None
    assert r.margin_pct is None
    assert r.lines[0].cost == D("1.00")
    assert r.lines[1].cost is None


def test_negative_margin_is_reported_not_hidden() -> None:
    r = price(quote(lines=(line("10", "1", unit_cost=D("1.5")),)))
    assert r.margin == D("-5.00")
    assert r.margin_pct == D("-50.00")


# ---------------------------------------------------------------- advance


@pytest.mark.parametrize(
    ("total", "pct", "currency", "expected"),
    [
        (D("10000.00"), D("30"), "USD", D("3000.00")),
        (D("1234.57"), D("33.3333"), "USD", D("411.52")),
        (D("1235"), D("50"), "JPY", D("618")),
        (D("100.001"), D("10"), "KWD", D("10.000")),
        (D("100"), D("0"), "EUR", D("0.00")),
        (D("100"), D("100"), "EUR", D("100.00")),
    ],
)
def test_advance_amount(total: Decimal, pct: Decimal, currency: str, expected: Decimal) -> None:
    assert advance_amount(total, pct, currency) == expected


def test_advance_percent_range() -> None:
    with pytest.raises(PricingError):
        advance_amount(D("100"), D("101"), "USD")


# ---------------------------------------------------------------- exhaustive: incoterms x currencies x discounts

CURRENCIES = ["USD", "EUR", "INR", "AED", "JPY", "KRW", "KWD", "BHD", "CLF"]
DISCOUNTS: list[dict[str, Decimal]] = [
    {},
    {"discount_pct": D("3.75")},
    {"discount_amount": D("12")},
]


def _check_invariants(r: QuoteResult) -> None:
    q = D(1).scaleb(-r.minor_units)
    amounts = [r.subtotal, r.discount, r.goods_value, r.freight, r.insurance, r.total]
    amounts += [x for ln in r.lines for x in (ln.gross, ln.discount, ln.net)]
    for amount in amounts:
        assert isinstance(amount, Decimal)
        assert amount == amount.quantize(q), amount
        assert amount.as_tuple().exponent == -r.minor_units
    for ln in r.lines:
        assert ln.net == ln.gross - ln.discount
    assert r.subtotal == sum((ln.net for ln in r.lines), D(0))
    assert r.goods_value == r.subtotal - r.discount
    assert r.total == r.goods_value + r.freight + r.insurance
    # Each printed amount is rounded once, so the drift from exact arithmetic is bounded.
    parts = 2 * len(r.lines) + 2
    assert abs(r.rounding_difference) <= parts * q / 2
    assert r.rounding_difference == r.total - r.exact_total


@pytest.mark.parametrize("incoterm", list(IncotermCode))
@pytest.mark.parametrize("currency", CURRENCIES)
@pytest.mark.parametrize("discount", DISCOUNTS, ids=["none", "pct", "amount"])
def test_every_incoterm_currency_and_discount(
    incoterm: IncotermCode, currency: str, discount: dict[str, Decimal]
) -> None:
    lines = (
        line("1250", "2.4375", discount_pct=D("1.5"), unit_cost=D("1.9")),
        line("17.5", "118.3333", unit_cost=D("101")),
        line("3", "0.3333"),
    )
    r = price(quote(incoterm, currency=currency, lines=lines, **charges_for(incoterm), **discount))
    _check_invariants(r)
    assert r.currency == currency
    if incoterm in FREIGHT_INCLUDED:
        assert r.freight > 0
    else:
        assert r.freight == 0
    if incoterm in INSURANCE_REQUIRED:
        assert r.insurance > 0
    else:
        assert r.insurance == 0
    assert r.cost_total is None  # the last line has no cost


# ---------------------------------------------------------------- property-style (seeded)


def _rand_decimal(rng: random.Random, max_int: int, places: int) -> Decimal:
    return D(rng.randint(0, max_int * 10**places)).scaleb(-places)


@pytest.mark.parametrize("seed", range(300))
def test_totals_always_equal_the_sum_of_parts(seed: int) -> None:
    rng = random.Random(seed)  # noqa: S311 - seeded, reproducible test data
    currency = rng.choice(CURRENCIES)
    incoterm = rng.choice(list(IncotermCode))
    lines = tuple(
        LineInput(
            quantity=_rand_decimal(rng, 50000, 3) + D("0.001"),
            unit_price=_rand_decimal(rng, 5000, 4),
            discount_pct=rng.choice([D(0), _rand_decimal(rng, 40, 2)]),
            unit_cost=rng.choice([None, _rand_decimal(rng, 5000, 4)]),
        )
        for _ in range(rng.randint(1, 12))
    )
    kw: dict[str, object] = {}
    if incoterm in FREIGHT_INCLUDED:
        kw["freight"] = D(rng.randint(1, 20000))
    if incoterm in INSURANCE_REQUIRED or (
        charge_rules(incoterm)[1] is ChargeRule.OPTIONAL and rng.random() < 0.5
    ):
        if rng.random() < 0.5:
            kw["insurance_rate_pct"] = _rand_decimal(rng, 2, 3) + D("0.001")
            kw["insurance_cover_pct"] = rng.choice([D(100), D(110), D(120)])
        else:
            kw["insurance"] = D(rng.randint(1, 500))
    if rng.random() < 0.3:
        kw["discount_pct"] = _rand_decimal(rng, 20, 2)
    r = price(quote(incoterm, currency=currency, lines=lines, **kw))
    _check_invariants(r)
    if all(ln.unit_cost is not None for ln in lines):
        assert r.cost_total == sum((ln.cost or D(0) for ln in r.lines), D(0))
        assert r.margin == r.goods_value - r.cost_total
    else:
        assert r.margin is None


@pytest.mark.parametrize("seed", range(100))
def test_insurance_premium_is_self_consistent(seed: int) -> None:
    rng = random.Random(10_000 + seed)  # noqa: S311 - seeded, reproducible test data
    rate = _rand_decimal(rng, 3, 3) + D("0.001")
    cover = rng.choice([D(100), D(110), D(125)])
    r = price(
        quote(
            IncotermCode.CIF,
            lines=(
                LineInput(quantity=D(rng.randint(1, 1000)), unit_price=_rand_decimal(rng, 500, 4)),
            ),
            freight=D(rng.randint(1, 5000)),
            insurance_rate_pct=rate,
            insurance_cover_pct=cover,
        )
    )
    # premium == rate x cover x CIF, to within one rounding of the premium itself.
    implied = rate / 100 * cover / 100 * r.total
    assert abs(implied - r.insurance) <= D("0.01")
