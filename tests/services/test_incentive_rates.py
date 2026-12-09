"""Incentive and refund rates from country-pack data in costing (ADR 0138): the pure resolver,
destination-scoped pack rates, and the engine's per-line amounts with caps."""

from __future__ import annotations

from datetime import date
from decimal import Decimal

import pytest

from app.core.order_constants import IncotermCode
from app.packs.in_.tariff import DATA as IN_DATA
from app.packs.tariff import IncentiveRate, RateAdjustment, TariffData
from app.services import costing
from app.services.incentive_rates import (
    CodeSource,
    LineFacts,
    RateStatus,
    resolve_line_rates,
    without_fx,
)

ON = date(2026, 12, 1)
# Inside the RoDTEP 50% window, 23.02-22.03.2026 (DGFT Notifications 60 and 66/2025-26).
HALVED = date(2026, 3, 1)


def facts(code: str | None, *, unit: str = "KGM", qty: str = "1000", no: int = 1) -> LineFacts:
    source = CodeSource.CLASSIFICATION if code else CodeSource.NONE
    return LineFacts(f"l{no}", no, Decimal(qty), unit, code, source)


# ---------------------------------------------------------------- the resolver


def test_a_verified_rate_is_applied_with_its_source_and_dates() -> None:
    (r,) = resolve_line_rates(
        "RODTEP", IN_DATA, [facts("09093129")], on=ON, destination="DE", confirm_unverified=False
    )
    assert r.status is RateStatus.APPLIED
    assert r.applied
    assert r.rate is not None
    assert r.rate.rate_pct == Decimal("1")
    assert r.rate.verified
    assert r.rate.valid_from == date(2024, 10, 10)
    assert r.rate.sources
    assert "Appendix" in r.rate.sources[0]
    assert r.cap_per_line_unit is None


def test_an_unverified_rate_is_shown_but_not_applied_until_confirmed() -> None:
    (shown,) = resolve_line_rates(
        "RODTEP",
        IN_DATA,
        [facts("29141100")],
        on=HALVED,
        destination="DE",
        confirm_unverified=False,
    )
    assert shown.status is RateStatus.UNVERIFIED
    assert not shown.applied
    assert shown.rate is not None
    assert not shown.rate.verified
    assert shown.rate.rate_pct == Decimal("0.35")
    assert shown.rate.notified_rate_pct == Decimal("0.7")
    (confirmed,) = resolve_line_rates(
        "RODTEP", IN_DATA, [facts("29141100")], on=HALVED, destination="DE", confirm_unverified=True
    )
    assert confirmed.applied
    assert confirmed.confirmed
    # Full rate from 01.04.2026, awaiting confirmation (Notification 74/2025-26 is ambiguous).
    (restored,) = resolve_line_rates(
        "RODTEP", IN_DATA, [facts("29141100")], on=ON, destination="DE", confirm_unverified=False
    )
    assert restored.status is RateStatus.UNVERIFIED
    assert restored.rate is not None
    assert restored.rate.rate_pct == Decimal("0.7")


def test_confirming_does_not_mark_verified_rates_as_confirmed() -> None:
    (r,) = resolve_line_rates(
        "RODTEP", IN_DATA, [facts("09093129")], on=ON, destination=None, confirm_unverified=True
    )
    assert r.applied
    assert not r.confirmed


@pytest.mark.parametrize(
    ("code", "status"),
    [
        (None, RateStatus.NO_CODE),
        ("9", RateStatus.NO_CODE),
        ("52052300", RateStatus.NO_RATE),
        ("0909.31.29", RateStatus.APPLIED),
    ],
)
def test_missing_codes_and_rates_say_why(code: str | None, status: RateStatus) -> None:
    (r,) = resolve_line_rates(
        "RODTEP", IN_DATA, [facts(code)], on=ON, destination=None, confirm_unverified=False
    )
    assert r.status is status


def test_no_rate_before_the_schedule_starts() -> None:
    (r,) = resolve_line_rates(
        "RODTEP",
        IN_DATA,
        [facts("09093129")],
        on=date(2024, 10, 9),
        destination=None,
        confirm_unverified=False,
    )
    assert r.status is RateStatus.NO_RATE


def test_no_pack_data_means_no_rate() -> None:
    (r,) = resolve_line_rates(
        "RODTEP", None, [facts("09093129")], on=ON, destination=None, confirm_unverified=False
    )
    assert r.status is RateStatus.NO_RATE


@pytest.mark.parametrize(
    ("unit", "cap"),
    [("KGM", Decimal("42")), ("TNE", Decimal("42000")), ("GRM", Decimal("0.042"))],
)
def test_caps_convert_to_the_line_unit(unit: str, cap: Decimal) -> None:
    # Shrimp: 3% capped at INR 42 per kg (Appendix 4R, chapter 03: no 50% limit).
    (r,) = resolve_line_rates(
        "RODTEP",
        IN_DATA,
        [facts("03061720", unit=unit)],
        on=ON,
        destination=None,
        confirm_unverified=False,
    )
    assert r.applied
    assert r.cap_per_line_unit == cap


def test_a_cap_in_a_unit_the_line_cannot_convert_to_is_not_applied() -> None:
    (r,) = resolve_line_rates(
        "RODTEP",
        IN_DATA,
        [facts("03061720", unit="C62")],
        on=ON,
        destination=None,
        confirm_unverified=False,
    )
    assert r.status is RateStatus.CAP_UNIT
    assert not r.applied


def test_a_cap_currency_without_a_rate_is_not_applied() -> None:
    rates = resolve_line_rates(
        "RODTEP",
        IN_DATA,
        [facts("03061720"), facts("09093129", no=2)],
        on=ON,
        destination=None,
        confirm_unverified=False,
    )
    usd = without_fx(rates, set(), "USD")
    assert [r.status for r in usd] == [RateStatus.FX_MISSING, RateStatus.APPLIED]
    assert [r.status for r in without_fx(rates, {"INR"}, "USD")] == [RateStatus.APPLIED] * 2
    # A cap in the sheet's own currency needs no rate.
    assert [r.status for r in without_fx(rates, set(), "INR")] == [RateStatus.APPLIED] * 2


# ---------------------------------------------------------------- destinations in pack data


def _data(*rates: IncentiveRate) -> TariffData:
    return TariffData(country="ZZ", rates=rates)


def test_rates_limited_to_destinations_apply_only_there() -> None:
    data = _data(
        IncentiveRate("DUTY_REFUND", "1234", Decimal("2"), date(2026, 1, 1)),
        IncentiveRate(
            "DUTY_REFUND", "123456", Decimal("5"), date(2026, 1, 1), destinations=frozenset({"US"})
        ),
    )
    us = data.incentive_rate("DUTY_REFUND", "12345678", ON, destination="US")
    de = data.incentive_rate("DUTY_REFUND", "12345678", ON, destination="DE")
    unknown = data.incentive_rate("DUTY_REFUND", "12345678", ON)
    assert us is not None
    assert us.rate_pct == Decimal("5")
    assert de is not None
    assert de.rate_pct == Decimal("2")
    assert unknown is not None
    assert unknown.rate_pct == Decimal("2")


def test_excluded_destinations_get_nothing_from_that_rate() -> None:
    data = _data(
        IncentiveRate(
            "DUTY_REFUND",
            "12",
            Decimal("2"),
            date(2026, 1, 1),
            excluded_destinations=frozenset({"NP"}),
        )
    )
    assert data.incentive_rate("DUTY_REFUND", "1234", ON, destination="NP") is None
    assert data.incentive_rate("DUTY_REFUND", "1234", ON, destination="DE") is not None
    assert [r.programme for r in data.incentive_rates("1234", ON, destination="DE")] == [
        "DUTY_REFUND"
    ]


@pytest.mark.parametrize(
    "kwargs",
    [
        {"destinations": frozenset({"usa"})},
        {"excluded_destinations": frozenset({"1A"})},
        {"destinations": frozenset({"US"}), "excluded_destinations": frozenset({"US"})},
    ],
)
def test_destination_lists_are_validated(kwargs: dict[str, frozenset[str]]) -> None:
    with pytest.raises(ValueError, match="destination"):
        IncentiveRate("X", "12", Decimal("1"), date(2026, 1, 1), **kwargs)


def test_adjustments_still_apply_to_destination_scoped_rates() -> None:
    data = TariffData(
        country="ZZ",
        rates=(
            IncentiveRate(
                "R",
                "30",
                Decimal("4"),
                date(2026, 1, 1),
                destinations=frozenset({"US"}),
            ),
        ),
        adjustments=(RateAdjustment("R", Decimal("0.5"), date(2026, 6, 1), verified=False),),
    )
    found = data.incentive_rate("R", "3004", ON, destination="US")
    assert found is not None
    assert (found.rate_pct, found.notified_rate_pct, found.verified) == (
        Decimal("2"),
        Decimal("4"),
        False,
    )


# ---------------------------------------------------------------- the engine, per line


def _input(
    *incentives: costing.IncentiveIn, fx: tuple[costing.FxRateIn, ...] = ()
) -> costing.CostingInput:
    return costing.CostingInput(
        currency="USD",
        lines=[
            costing.CostLineIn(
                quantity=Decimal("1000"), unit="KGM", unit_cost=Decimal("2"), ref="a"
            ),
            costing.CostLineIn(
                quantity=Decimal("500"), unit="KGM", unit_cost=Decimal("4"), ref="b"
            ),
        ],
        margin_pct=Decimal("20"),
        incoterm=IncotermCode.FOB,
        fx_rates=fx,
        incentives=incentives,
    )


def test_per_line_rates_are_rounded_per_line_and_summed() -> None:
    result = costing.calculate(
        _input(
            costing.IncentiveIn(
                "RODTEP",
                "RoDTEP",
                lines=(
                    costing.IncentiveLineIn(0, Decimal("1")),
                    costing.IncentiveLineIn(1, Decimal("0.333")),
                ),
            )
        )
    )
    fob = result.term(IncotermCode.FOB)
    (inc,) = fob.incentives
    assert inc.rate_pct is None
    # FOB line totals: 2500.00 and 2500.00 (cost / 0.8).
    assert [x.amount for x in inc.lines] == [Decimal("25.00"), Decimal("8.33")]
    assert inc.amount == Decimal("33.33") == sum(x.amount for x in inc.lines)
    assert fob.margin_with_incentives == fob.margin_amount + Decimal("33.33")
    # EXW never carries incentives; other terms carry the FOB-based amount.
    assert result.term(IncotermCode.EXW).incentives == ()
    assert result.term(IncotermCode.CIF).incentives_total == Decimal("33.33")


def test_a_cap_limits_a_line_and_converts_its_currency() -> None:
    capped = costing.IncentiveIn(
        "RODTEP",
        "RoDTEP",
        lines=(
            costing.IncentiveLineIn(
                0, Decimal("3"), cap_per_unit=Decimal("4.2"), cap_currency="INR"
            ),
        ),
    )
    # 3% of 2500.00 = 75.00; cap INR 4.2/kg x 1000 kg = INR 4200 = USD 50.00 at 84.
    result = costing.calculate(_input(capped, fx=(costing.FxRateIn("USD", "INR", Decimal("84")),)))
    (inc,) = result.term(IncotermCode.FOB).incentives
    (line,) = inc.lines
    assert (line.amount, line.capped) == (Decimal("50.00"), True)
    with pytest.raises(costing.CostingError) as exc:
        costing.calculate(_input(capped))
    assert exc.value.code == "fx_rate_missing"


def test_a_programme_with_no_applicable_line_earns_nothing() -> None:
    result = costing.calculate(_input(costing.IncentiveIn("RODTEP", "RoDTEP")))
    (inc,) = result.term(IncotermCode.FOB).incentives
    assert inc.amount == Decimal("0")
    assert inc.lines == ()


@pytest.mark.parametrize(
    ("incentive", "code"),
    [
        (
            costing.IncentiveIn(
                "R", "R", rate_pct=Decimal("1"), lines=(costing.IncentiveLineIn(0, Decimal("1")),)
            ),
            "incentive_rate_or_lines",
        ),
        (
            costing.IncentiveIn("R", "R", lines=(costing.IncentiveLineIn(5, Decimal("1")),)),
            "incentive_line_unknown",
        ),
        (
            costing.IncentiveIn(
                "R",
                "R",
                lines=(
                    costing.IncentiveLineIn(0, Decimal("1")),
                    costing.IncentiveLineIn(0, Decimal("2")),
                ),
            ),
            "incentive_line_unknown",
        ),
        (
            costing.IncentiveIn("R", "R", lines=(costing.IncentiveLineIn(0, Decimal("100")),)),
            "percent_out_of_range",
        ),
        (
            costing.IncentiveIn(
                "R",
                "R",
                lines=(costing.IncentiveLineIn(0, Decimal("1"), cap_per_unit=Decimal("1")),),
            ),
            "incentive_cap_currency",
        ),
        (
            costing.IncentiveIn(
                "R", "R", lines=(costing.IncentiveLineIn(0, Decimal("1"), Decimal("-1"), "INR"),)
            ),
            "negative_amount",
        ),
        (
            costing.IncentiveIn(
                "R", "R", lines=(costing.IncentiveLineIn(0, Decimal("1"), Decimal("1"), "XXX"),)
            ),
            "unknown_currency",
        ),
    ],
)
def test_invalid_per_line_incentives_are_refused(incentive: costing.IncentiveIn, code: str) -> None:
    with pytest.raises(costing.CostingError) as exc:
        costing.calculate(_input(incentive))
    assert exc.value.code == code


def test_floats_are_refused_in_line_rates() -> None:
    with pytest.raises(TypeError):
        costing.IncentiveLineIn(0, 1.5)  # type: ignore[arg-type]
