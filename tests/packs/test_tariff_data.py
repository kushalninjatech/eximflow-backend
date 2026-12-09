"""Pack tariff-line data (ADR 0084): export policy and incentive rates, effective-dated."""

from __future__ import annotations

from datetime import date
from decimal import Decimal

import pytest

from app.packs.in_.tariff import DATA as IN_DATA
from app.packs.registry import get_pack
from app.packs.tariff import (
    ExportPolicy,
    IncentiveRate,
    PolicyBasis,
    PolicyRule,
    RateAdjustment,
    TariffData,
)
from app.packs.tariff_registry import TARIFF_DATA, tariff_data

D = date


def _data(**kw: object) -> TariffData:
    base: dict[str, object] = {"country": "ZZ", "policy_default": ExportPolicy.FREE}
    base.update(kw)
    return TariffData(**base)  # type: ignore[arg-type]


def test_registry_has_india_and_china() -> None:
    assert set(TARIFF_DATA) == {"IN", "CN"}
    assert tariff_data("in") is IN_DATA
    assert tariff_data("DE") is None
    assert tariff_data(None) is None


def test_india_sample_codes_are_valid_itc_hs_items() -> None:
    pack = get_pack("IN")
    for rate in IN_DATA.rates:
        assert pack.validate_tariff_code(rate.prefix).ok, rate.prefix
        assert pack.incentive_program(rate.programme) is not None


def test_india_default_policy_is_free_but_not_complete() -> None:
    result = IN_DATA.export_policy("29141100", D(2026, 12, 1))
    assert result.policy is ExportPolicy.FREE
    assert result.basis is PolicyBasis.DEFAULT
    assert result.rules_complete is False
    assert "2.01" in result.source


def test_india_acetone_rate_before_and_after_the_2026_limit() -> None:
    (before,) = IN_DATA.incentive_rates("29141100", D(2025, 6, 1))
    assert before.programme == "RODTEP"
    assert before.rate_pct == Decimal("0.7000")
    assert before.verified is True
    (after,) = IN_DATA.incentive_rates("29141100", D(2026, 3, 1))
    assert after.rate_pct == Decimal("0.3500")
    assert after.notified_rate_pct == Decimal("0.7")
    assert after.verified is False
    assert after.valid_from == D(2026, 2, 23)
    assert len(after.sources) == 2
    (restored,) = IN_DATA.incentive_rates("29141100", D(2026, 12, 1))
    assert (restored.rate_pct, restored.verified) == (Decimal("0.7000"), False)


def test_india_chapters_1_to_24_keep_the_full_rate_and_cap() -> None:
    (shrimp,) = IN_DATA.incentive_rates("03061720", D(2026, 3, 1))
    assert shrimp.rate_pct == Decimal("3.0000")
    assert shrimp.cap_amount == Decimal("42.0000")
    assert (shrimp.cap_currency, shrimp.cap_unit) == ("INR", "KGM")
    assert shrimp.verified is True


def test_india_cap_is_halved_with_the_rate_outside_chapters_1_to_24() -> None:
    (lldpe,) = IN_DATA.incentive_rates("39011010", D(2026, 3, 1))
    assert (lldpe.rate_pct, lldpe.cap_amount) == (Decimal("0.7500"), Decimal("0.5000"))
    assert lldpe.notified_cap_amount == Decimal("1")


def test_no_rate_before_the_schedule_or_for_an_unlisted_code() -> None:
    assert IN_DATA.incentive_rates("29141100", D(2024, 10, 9)) == ()
    assert IN_DATA.incentive_rates("52052300", D(2025, 1, 1)) == ()


def test_longest_prefix_and_latest_start_win() -> None:
    data = _data(
        policy_rules=(
            PolicyRule("09", ExportPolicy.RESTRICTED, valid_from=D(2020, 1, 1)),
            PolicyRule("0909", ExportPolicy.PROHIBITED, "Not permitted", valid_from=D(2025, 1, 1)),
            PolicyRule(
                "0909", ExportPolicy.STE, valid_from=D(2025, 6, 1), valid_to=D(2025, 12, 31)
            ),
        )
    )
    assert data.export_policy("09093129", D(2024, 1, 1)).policy is ExportPolicy.RESTRICTED
    assert data.export_policy("09093129", D(2025, 3, 1)).policy is ExportPolicy.PROHIBITED
    mid = data.export_policy("09093129", D(2025, 7, 1))
    assert (mid.policy, mid.basis, mid.matched_prefix) == (
        ExportPolicy.STE,
        PolicyBasis.LISTED,
        "0909",
    )
    assert data.export_policy("09093129", D(2026, 1, 1)).policy is ExportPolicy.PROHIBITED
    assert data.export_policy("10063020", D(2026, 1, 1)).basis is PolicyBasis.DEFAULT


def test_no_default_policy_is_basis_none() -> None:
    result = _data(policy_default=None).export_policy("10063020", D(2026, 1, 1))
    assert (result.policy, result.basis) == (None, PolicyBasis.NONE)


def test_rates_pick_one_per_programme_with_the_most_specific_prefix() -> None:
    data = _data(
        rates=(
            IncentiveRate("A", "29", Decimal("1"), D(2024, 1, 1)),
            IncentiveRate("A", "291411", Decimal("2"), D(2024, 1, 1)),
            IncentiveRate("A", "291411", Decimal("3"), D(2025, 1, 1), valid_to=D(2025, 12, 31)),
            IncentiveRate("B", "2914", Decimal("0.5"), D(2024, 1, 1)),
        )
    )
    rates = {r.programme: r for r in data.incentive_rates("29141100", D(2025, 6, 1))}
    assert rates["A"].rate_pct == Decimal("3.0000")
    assert rates["B"].rate_pct == Decimal("0.5000")
    later = {r.programme: r for r in data.incentive_rates("29141100", D(2026, 6, 1))}
    assert later["A"].rate_pct == Decimal("2.0000")


def test_adjustments_stack_and_narrow_the_validity_window() -> None:
    data = _data(
        rates=(IncentiveRate("A", "2914", Decimal("2"), D(2024, 1, 1), valid_to=D(2027, 1, 1)),),
        adjustments=(
            RateAdjustment("A", Decimal("0.5"), D(2025, 1, 1), note="half"),
            RateAdjustment("A", Decimal("0.5"), D(2025, 6, 1), valid_to=D(2026, 1, 1)),
            RateAdjustment("B", Decimal("0"), D(2024, 1, 1)),
        ),
    )
    (r,) = data.incentive_rates("29141100", D(2025, 7, 1))
    assert r.rate_pct == Decimal("0.5000")
    assert (r.valid_from, r.valid_to) == (D(2025, 6, 1), D(2026, 1, 1))
    assert r.notes == ("half",)


@pytest.mark.parametrize("prefix", ["", "1", "12345678901234", "29.14"])
def test_bad_prefixes_are_refused(prefix: str) -> None:
    with pytest.raises(ValueError, match="prefix"):
        PolicyRule(prefix, ExportPolicy.FREE)


def test_rate_invariants() -> None:
    with pytest.raises(ValueError, match="0-100"):
        IncentiveRate("A", "29", Decimal("101"), D(2024, 1, 1))
    with pytest.raises(ValueError, match="cap"):
        IncentiveRate("A", "29", Decimal("1"), D(2024, 1, 1), cap_amount=Decimal("1"))
    with pytest.raises(ValueError, match="before"):
        IncentiveRate("A", "29", Decimal("1"), D(2024, 1, 1), valid_to=D(2023, 1, 1))
