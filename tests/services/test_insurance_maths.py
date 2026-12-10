"""The arithmetic of an insurance declaration (ADR 0354 "Declarations", #252): the CIF basis per
Incoterm, the insured value with the uplift, the premium with the rate and the minimum, the
rounding to the currency's minor unit, and the late rule. Pure and hermetic."""

from __future__ import annotations

from datetime import date
from decimal import Decimal

import pytest
from hypothesis import given
from hypothesis import strategies as st

from app.core.shipment_constants import IncotermCode
from app.services import insurance_maths as maths
from app.services.payments.money import digits, fits_minor_unit

D = Decimal
FREIGHT_EXCLUDED = {"EXW", "FCA", "FAS", "FOB"}
FREIGHT_INCLUDED = {"CFR", "CIF", "CPT", "CIP", "DAP", "DPU", "DDP"}


def declare(
    incoterm: str,
    invoice: str = "100000.00",
    freight: str | None = "4000.00",
    *,
    currency: str = "USD",
    uplift: str = "10",
    rate: str = "0.075",
    minimum: str | None = "25.00",
) -> maths.Declared:
    return maths.declare(
        incoterm=IncotermCode(incoterm),
        invoice=D(invoice),
        freight=D(freight) if freight is not None else None,
        currency=currency,
        uplift_pct=D(uplift),
        rate_pct=D(rate),
        min_premium=D(minimum) if minimum is not None else None,
    )


def test_every_incoterm_is_in_exactly_one_group() -> None:
    assert {c.value for c in IncotermCode} == FREIGHT_EXCLUDED | FREIGHT_INCLUDED
    assert not FREIGHT_EXCLUDED & FREIGHT_INCLUDED


def test_ac1_fob_values() -> None:
    d = declare("FOB")
    assert (d.cif, d.insured, d.premium) == (D("104000.00"), D("114400.00"), D("85.80"))


@pytest.mark.parametrize("incoterm", sorted(FREIGHT_EXCLUDED))
def test_freight_is_added_when_the_term_excludes_the_main_carriage(incoterm: str) -> None:
    assert declare(incoterm).cif == D("104000.00")
    assert maths.needs_freight(IncotermCode(incoterm))


@pytest.mark.parametrize("incoterm", sorted(FREIGHT_INCLUDED))
def test_freight_is_not_added_when_the_price_includes_it(incoterm: str) -> None:
    assert declare(incoterm).cif == D("100000.00")
    # A freight figure sent anyway is not added twice; none is needed.
    assert declare(incoterm, freight=None).cif == D("100000.00")
    assert not maths.needs_freight(IncotermCode(incoterm))


def test_a_term_that_excludes_freight_cannot_be_computed_without_it() -> None:
    with pytest.raises(ValueError, match="needs the freight"):
        declare("FOB", freight=None)


def test_the_minimum_premium_applies_when_the_rate_gives_less() -> None:
    d = declare("CIF", invoice="1000.00", freight=None)  # 1,100.00 x 0.075 % = 0.825
    assert d.insured == D("1100.00")
    assert d.premium == D("25.00")


def test_no_minimum_means_the_rated_premium() -> None:
    assert declare("CIF", invoice="1000.00", freight=None, minimum=None).premium == D("0.83")


def test_rounding_is_half_up_once_per_figure() -> None:
    # 1,000.01 x 1.10 = 1,100.011 -> 1,100.01; x 0.075 % = 0.82500..., half up -> 0.83.
    d = declare("CIF", invoice="1000.01", freight=None, minimum=None)
    assert d.insured == D("1100.01")
    assert d.premium == D("0.83")


def test_zero_decimal_currency_rounds_to_whole_units() -> None:
    d = declare("FOB", invoice="1000000", freight="40000", currency="JPY", minimum="500")
    assert (d.cif, d.insured, d.premium) == (D("1040000"), D("1144000"), D("858"))


def test_three_decimal_currency_keeps_three_places() -> None:
    d = declare("CIF", invoice="1000.005", freight=None, currency="KWD", minimum=None)
    assert d.cif == D("1000.005")
    assert d.insured == D("1100.006")  # 1,100.0055 rounds half up
    assert d.premium == D("0.825")


@pytest.mark.parametrize(
    ("declared_on", "late"),
    [
        (date(2026, 12, 11), False),
        (date(2026, 12, 12), False),  # the sailing day itself, window 0
        (date(2026, 12, 13), True),
    ],
)
def test_late_with_a_zero_day_window(declared_on: date, late: bool) -> None:
    assert maths.is_late(declared_on, date(2026, 12, 12), 0) is late


def test_late_with_a_window_of_days() -> None:
    sailing = date(2026, 12, 12)
    assert maths.deadline(sailing, 3) == date(2026, 12, 15)
    assert not maths.is_late(date(2026, 12, 15), sailing, 3)
    assert maths.is_late(date(2026, 12, 16), sailing, 3)


# ---------------------------------------------------------------- AC6: properties

CURRENCIES = st.sampled_from(["USD", "EUR", "INR", "JPY", "KWD"])
INCOTERMS = st.sampled_from(list(IncotermCode))


def _amount(currency: str, high: int) -> st.SearchStrategy[Decimal]:
    return st.integers(min_value=1, max_value=high * 10 ** digits(currency)).map(
        lambda n: Decimal(n).scaleb(-digits(currency))
    )


@st.composite
def declarations(draw: st.DrawFn) -> tuple[maths.Declared, Decimal, str]:
    currency = draw(CURRENCIES)
    incoterm = draw(INCOTERMS)
    invoice = draw(_amount(currency, 10_000_000))
    freight = draw(_amount(currency, 500_000)) if maths.needs_freight(incoterm) else None
    uplift = Decimal(draw(st.integers(min_value=0, max_value=1_000_000))).scaleb(-4)
    rate = Decimal(draw(st.integers(min_value=0, max_value=1_000_000))).scaleb(-4)
    minimum = draw(_amount(currency, 1000))
    result = maths.declare(
        incoterm=incoterm,
        invoice=invoice,
        freight=freight,
        currency=currency,
        uplift_pct=uplift,
        rate_pct=rate,
        min_premium=minimum,
    )
    return result, minimum, currency


@given(declarations())
def test_ac6_maths_properties(case: tuple[maths.Declared, Decimal, str]) -> None:
    d, minimum, currency = case
    assert d.premium >= minimum
    assert d.insured >= d.cif
    assert d.cif > 0
    for figure in (d.cif, d.insured, d.premium):
        assert fits_minor_unit(figure, currency)
