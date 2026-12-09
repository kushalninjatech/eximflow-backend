"""Incentive and refund rates as dated pack data (ADR 0084, ADR 0126), for every pack that has
them: dated, never overlapping, sourced, valid codes of a real programme; unverified figures never
reach automatic costing; China's export VAT rebate changes of 2024-2026."""

from __future__ import annotations

import itertools
from datetime import date
from decimal import Decimal

import pytest

from app.packs.cn.tariff import DATA as CN_DATA
from app.packs.in_.tariff import DATA as IN_DATA
from app.packs.registry import get_pack
from app.packs.tariff import IncentiveRate, TariffData
from app.packs.tariff_registry import TARIFF_DATA

DATA = list(TARIFF_DATA.values())
RATES = [(d, r) for d in DATA for r in d.rates]
RATE_IDS = [f"{d.country}-{r.programme}-{r.prefix}-{r.valid_from}" for d, r in RATES]


@pytest.mark.parametrize(("data", "rate"), RATES, ids=RATE_IDS)
def test_rate_is_dated_sourced_and_valid(data: TariffData, rate: IncentiveRate) -> None:
    pack = get_pack(data.country)
    programme = pack.incentive_program(rate.programme)
    assert programme is not None, rate.programme
    assert rate.source.startswith("https://")
    assert rate.valid_to is None or rate.valid_from <= rate.valid_to
    assert Decimal(0) <= rate.rate_pct <= Decimal(100)
    # The prefix is a code (or a leading part of one) of the pack's export schedule.
    digits = pack.tariff.digits_for(programme.direction)
    assert len(rate.prefix) <= max(digits)
    if len(rate.prefix) in digits:
        assert pack.validate_tariff_code(rate.prefix, programme.direction).ok, rate.prefix


@pytest.mark.parametrize("data", DATA, ids=[d.country for d in DATA])
def test_rates_of_one_code_never_overlap(data: TariffData) -> None:
    keyed: dict[tuple[str, str], list[IncentiveRate]] = {}
    for r in data.rates:
        keyed.setdefault((r.programme, r.prefix), []).append(r)
    for key, rows in keyed.items():
        rows.sort(key=lambda r: r.valid_from)
        for a, b in itertools.pairwise(rows):
            assert a.valid_to is not None, key
            assert a.valid_to < b.valid_from, key


@pytest.mark.parametrize("data", DATA, ids=[d.country for d in DATA])
def test_data_cites_sources_and_adjustments_are_dated(data: TariffData) -> None:
    assert data.sources
    assert all(s.startswith("https://") for s in data.sources)
    for adj in data.adjustments:
        assert adj.valid_to is None or adj.valid_from <= adj.valid_to
        assert adj.source.startswith("https://")
        assert get_pack(data.country).incentive_program(adj.programme) is not None


# ------------------------------------------------------------------ costing gate


def test_unverified_rates_are_shown_but_never_costed() -> None:
    """India's 50% RoDTEP limit outside chapters 1-24 (23.02-22.03.2026) awaits sign-off."""
    shown = IN_DATA.incentive_rates("39011010", date(2026, 3, 1))
    assert [r.verified for r in shown] == [False]
    assert IN_DATA.costing_rates("39011010", date(2026, 3, 1)) == ()
    # Restored from 23.03.2026: the verified notified rate is costed again to 31.03.2026.
    (restored,) = IN_DATA.costing_rates("39011010", date(2026, 3, 31))
    assert restored.rate_pct == Decimal("1.5000")
    # From 01.04.2026 the full rate is shown but awaits confirmation (Notification 74/2025-26).
    (april,) = IN_DATA.incentive_rates("39011010", date(2026, 12, 1))
    assert (april.rate_pct, april.verified) == (Decimal("1.5000"), False)
    assert IN_DATA.costing_rates("39011010", date(2026, 12, 1)) == ()
    # Before the unverified limit, the verified notified rate is costed.
    (costed,) = IN_DATA.costing_rates("39011010", date(2025, 6, 1))
    assert costed.verified
    assert costed.rate_pct == Decimal("1.5000")
    # Chapters 1-24 are outside the limit: still verified, still costed.
    (shrimp,) = IN_DATA.costing_rates("03061720", date(2026, 3, 1))
    assert shrimp.rate_pct == Decimal("3.0000")


def test_every_cn_rate_is_verified_and_costable() -> None:
    assert all(r.verified for r in CN_DATA.rates)
    on = date(2026, 5, 1)
    for r in CN_DATA.rates:
        assert CN_DATA.costing_rates(r.prefix, on) == CN_DATA.incentive_rates(r.prefix, on)


# ------------------------------------------------------------------ China, 2024-2026


@pytest.mark.parametrize(
    ("code", "on", "pct"),
    [
        ("8507600010", date(2024, 11, 30), None),  # before the first change listed: no data
        ("8507600010", date(2024, 12, 1), "9"),
        ("8507600010", date(2026, 3, 31), "9"),
        ("8507600010", date(2026, 4, 1), "6"),
        ("8507600010", date(2026, 12, 31), "6"),
        ("8507600010", date(2027, 1, 1), "0"),
        ("8541420000", date(2025, 8, 1), "9"),
        ("8541420000", date(2026, 4, 1), "0"),
        ("7408110000", date(2025, 1, 15), "0"),
        ("2710192300", date(2026, 7, 1), "9"),
        ("2841900010", date(2026, 3, 31), None),
        ("2841900010", date(2026, 4, 1), "0"),
        ("2841900090", date(2026, 4, 1), None),  # a sibling of a listed 10-digit code
        ("8506500000", date(2026, 6, 1), "6"),
        ("8506500000", date(2027, 6, 1), "0"),
        ("9403600000", date(2026, 6, 1), None),  # not a changed code: check the library
    ],
)
def test_cn_vat_rebate_rate_on_a_date(code: str, on: date, pct: str | None) -> None:
    found = CN_DATA.incentive_rates(code, on)
    if pct is None:
        assert found == ()
        return
    (rate,) = found
    assert rate.programme == "VAT_REBATE"
    assert rate.rate_pct == Decimal(pct)
    assert rate.sources
    assert rate.sources[0].startswith("https://szs.mof.gov.cn/")


def test_cn_rates_cite_the_announcement_annexes() -> None:
    annexes = {r.source for r in CN_DATA.rates}
    assert annexes == {
        "https://szs.mof.gov.cn/zhengcefabu/202411/P020241115588649278131.pdf",
        "https://szs.mof.gov.cn/zhengcefabu/202411/P020241115588649495755.pdf",
        "https://szs.mof.gov.cn/zhengcefabu/202601/P020260109557339206884.pdf",
        "https://szs.mof.gov.cn/zhengcefabu/202601/P020260109557339413738.pdf",
    }
