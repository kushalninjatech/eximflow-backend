"""Landed freight cost (exact Decimal) and the recommendation between quotes."""

from __future__ import annotations

import uuid
from datetime import date
from decimal import Decimal

import pytest

from app.core.tracking_constants import (
    ChargeBasis,
    ChargeCode,
    ChargeSide,
    QuoteExclusion,
    RecommendationTag,
)
from app.services.freight.landed_cost import (
    ChargeInput,
    Money,
    QuoteFacts,
    charge_quantity,
    compare_quotes,
    landed_cost,
    price_charge,
)

TODAY = date(2031, 3, 1)
C, B, S = ChargeBasis.PER_CONTAINER, ChargeBasis.PER_BL, ChargeBasis.PER_SHIPMENT


def ch(
    code: ChargeCode,
    amount: str,
    *,
    side: ChargeSide = ChargeSide.FREIGHT,
    basis: ChargeBasis = C,
    ccy: str = "USD",
) -> ChargeInput:
    return ChargeInput(code, side, basis, Decimal(amount), ccy)


STANDARD = (
    ch(ChargeCode.OCEAN, "1800"),
    ch(ChargeCode.BAF, "250.50"),
    ch(ChargeCode.PSS, "100"),
    ch(ChargeCode.THC, "180", side=ChargeSide.ORIGIN),
    ch(ChargeCode.DOC, "45", side=ChargeSide.ORIGIN, basis=B),
    ch(ChargeCode.THC, "210", side=ChargeSide.DESTINATION),
    ch(ChargeCode.DO, "60", side=ChargeSide.DESTINATION, basis=S),
)


def test_landed_cost_sums_ocean_surcharges_and_local_charges() -> None:
    cost = landed_cost(STANDARD, 2)
    # (1800 + 250.50 + 100 + 180 + 210) x 2 + 45 + 60
    assert cost.total == Decimal("5186.00")
    assert cost.currency == "USD"
    assert cost.by_side[ChargeSide.FREIGHT] == {"USD": Decimal("4301.00")}
    assert cost.by_side[ChargeSide.ORIGIN] == {"USD": Decimal("405.00")}
    assert cost.by_side[ChargeSide.DESTINATION] == {"USD": Decimal("480.00")}
    assert cost.issues == ()
    assert [line.quantity for line in cost.lines] == [2, 2, 2, 2, 1, 2, 1]


@pytest.mark.parametrize(("basis", "count", "qty"), [(C, 1, 1), (C, 7, 7), (B, 7, 1), (S, 7, 1)])
def test_charge_quantity(basis: ChargeBasis, count: int, qty: int) -> None:
    assert charge_quantity(basis, count) == qty


def test_container_count_must_be_positive() -> None:
    with pytest.raises(ValueError, match="at least 1"):
        charge_quantity(C, 0)


@pytest.mark.parametrize(
    ("amount", "ccy", "count", "expected"),
    [
        ("33.335", "USD", 3, Decimal("100.01")),  # 100.005 -> half up, rounded once
        ("1000.5", "JPY", 1, Decimal("1001")),
        ("10.0005", "KWD", 1, Decimal("10.001")),
        ("0.0049", "EUR", 1, Decimal("0.00")),
    ],
)
def test_each_line_is_rounded_once_to_the_minor_unit(
    amount: str, ccy: str, count: int, expected: Decimal
) -> None:
    assert price_charge(ch(ChargeCode.OCEAN, amount, ccy=ccy), count).amount == expected


def test_floats_and_negative_charges_are_refused() -> None:
    with pytest.raises(TypeError):
        price_charge(ChargeInput(ChargeCode.OCEAN, ChargeSide.FREIGHT, C, 1.5, "USD"), 1)  # type: ignore[arg-type]
    with pytest.raises(ValueError, match="negative"):
        price_charge(ch(ChargeCode.OCEAN, "-1"), 1)


def test_mixed_currencies_have_no_single_total() -> None:
    cost = landed_cost([ch(ChargeCode.OCEAN, "1000"), ch(ChargeCode.THC, "9000", ccy="INR")], 1)
    assert cost.total is None
    assert cost.totals == {"USD": Decimal("1000.00"), "INR": Decimal("9000.00")}
    assert QuoteExclusion.MIXED_CURRENCY in cost.issues


def test_missing_ocean_freight_is_an_issue() -> None:
    assert QuoteExclusion.NO_OCEAN_FREIGHT in landed_cost([ch(ChargeCode.THC, "100")], 1).issues
    assert QuoteExclusion.NO_TOTAL in landed_cost([], 1).issues


def total_property(charges: tuple[ChargeInput, ...], count: int) -> None:
    cost = landed_cost(charges, count)
    assert cost.total == sum((line.amount for line in cost.lines), Decimal(0))


@pytest.mark.parametrize("count", [1, 2, 3, 10, 999])
def test_total_is_the_exact_sum_of_printed_lines(count: int) -> None:
    total_property((*STANDARD, ch(ChargeCode.CAF, "12.345"), ch(ChargeCode.EBS, "0.005")), count)


# ---------------------------------------------------------------- compare


def quote(
    charges: tuple[ChargeInput, ...] = STANDARD,
    *,
    transit: int | None = 21,
    free: int | None = 7,
    per_diem: str | None = None,
    valid: date | None = None,
    review: bool = False,
    count: int = 1,
) -> QuoteFacts:
    return QuoteFacts(
        id=uuid.uuid4(),
        container_count=count,
        charges=charges,
        transit_days=transit,
        free_days_destination=free,
        per_diem_amount=Decimal(per_diem) if per_diem else None,
        per_diem_currency="USD" if per_diem else None,
        valid_until=valid,
        needs_review=review,
    )


def ocean(amount: str, ccy: str = "USD") -> tuple[ChargeInput, ...]:
    return (ch(ChargeCode.OCEAN, amount, ccy=ccy),)


def test_cheapest_fastest_most_free_days_and_best_value() -> None:
    cheap = quote(ocean("2000"), transit=25, free=4)
    fast = quote(ocean("2300"), transit=16, free=7)
    roomy = quote(ocean("2200"), transit=22, free=14, per_diem="50")
    result = compare_quotes([cheap, fast, roomy], today=TODAY)
    assert result.currency == "USD"
    assert result.baseline_free_days == 4
    assert result.score(cheap.id).tags == (RecommendationTag.CHEAPEST,)
    assert result.score(fast.id).tags == (RecommendationTag.FASTEST,)
    # 10 extra free days x 50/day = 500 of value: 2200 - 500 = 1700 beats 2000.
    roomy_score = result.score(roomy.id)
    assert roomy_score.free_days_value == Decimal("500")
    assert roomy_score.adjusted == Decimal("1700.00")
    assert roomy_score.tags == (RecommendationTag.MOST_FREE_DAYS, RecommendationTag.BEST_VALUE)
    assert result.recommended == roomy.id


def test_without_a_per_diem_free_days_are_not_valued() -> None:
    cheap = quote(ocean("2000"), free=4)
    roomy = quote(ocean("2200"), free=14)
    result = compare_quotes([cheap, roomy], today=TODAY)
    assert result.score(roomy.id).free_days_value is None
    assert result.recommended == cheap.id


def test_assumed_per_diem_values_free_days_for_all() -> None:
    cheap = quote(ocean("2000"), free=4, count=2)
    roomy = quote(ocean("1200"), free=10, count=2)
    result = compare_quotes(
        [cheap, roomy], today=TODAY, assumed_per_diem=Money(Decimal("40.00"), "USD")
    )
    # (10 - 4) x 40 x 2 containers
    assert result.score(roomy.id).free_days_value == Decimal("480.00")


def test_assumed_per_diem_in_another_currency_is_ignored() -> None:
    a, b = quote(ocean("2000"), free=4), quote(ocean("2100"), free=14)
    result = compare_quotes([a, b], today=TODAY, assumed_per_diem=Money(Decimal("40"), "EUR"))
    assert result.score(b.id).free_days_value is None
    assert result.recommended == a.id


def test_ties_go_to_the_faster_then_the_first() -> None:
    slow = quote(ocean("2000"), transit=25)
    quick = quote(ocean("2000"), transit=20)
    assert compare_quotes([slow, quick], today=TODAY).recommended == quick.id
    first, second = quote(ocean("2000")), quote(ocean("2000"))
    assert compare_quotes([first, second], today=TODAY).recommended == first.id


@pytest.mark.parametrize(
    ("q", "reason"),
    [
        (quote(ocean("100"), valid=date(2031, 2, 28)), QuoteExclusion.EXPIRED),
        (quote(ocean("100"), review=True), QuoteExclusion.NEEDS_REVIEW),
        (quote((ch(ChargeCode.THC, "100"),)), QuoteExclusion.NO_OCEAN_FREIGHT),
        (
            quote((ch(ChargeCode.OCEAN, "100"), ch(ChargeCode.THC, "5", ccy="EUR"))),
            QuoteExclusion.MIXED_CURRENCY,
        ),
        (quote(()), QuoteExclusion.NO_OCEAN_FREIGHT),
    ],
)
def test_exclusions(q: QuoteFacts, reason: QuoteExclusion) -> None:
    ok = quote(ocean("5000"))
    result = compare_quotes([q, ok], today=TODAY)
    assert result.score(q.id).excluded is reason
    assert result.recommended == ok.id


def test_valid_until_today_is_still_valid() -> None:
    q = quote(ocean("100"), valid=TODAY)
    assert compare_quotes([q], today=TODAY).recommended == q.id


def test_the_majority_currency_is_compared_others_excluded() -> None:
    usd1, usd2 = quote(ocean("2000")), quote(ocean("2100"))
    eur = quote(ocean("100", "EUR"))
    result = compare_quotes([eur, usd1, usd2], today=TODAY)
    assert result.currency == "USD"
    assert result.score(eur.id).excluded is QuoteExclusion.OTHER_CURRENCY
    assert result.recommended == usd1.id


def test_no_eligible_quotes() -> None:
    result = compare_quotes([quote(ocean("1"), review=True)], today=TODAY)
    assert result.recommended is None
    assert result.currency is None
    assert compare_quotes([], today=TODAY).scores == ()


def test_quotes_without_transit_or_free_days_are_still_compared() -> None:
    a = quote(ocean("2000"), transit=None, free=None)
    b = quote(ocean("2100"), transit=None, free=None)
    result = compare_quotes([a, b], today=TODAY)
    assert result.recommended == a.id
    assert RecommendationTag.FASTEST not in result.score(a.id).tags
    assert RecommendationTag.MOST_FREE_DAYS not in result.score(a.id).tags
