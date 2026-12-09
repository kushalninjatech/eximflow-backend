"""India money sources (#347): official sources for the banking, realisation and incentive data,
and the dated corrections the official texts require."""

from __future__ import annotations

from datetime import date
from decimal import Decimal
from urllib.parse import urlparse

from app.packs.in_ import tariff

OFFICIAL = (".gov.in", ".nic.in")


def _official(url: str) -> bool:
    host = urlparse(url).hostname or ""
    return url.startswith("https://") and host.endswith(OFFICIAL)


def test_money_sources_are_official() -> None:
    replaced = (
        tariff.NOTIFICATION_60_2025,
        tariff.CORRIGENDUM_60_2025,
        tariff.NOTIFICATION_66_2025,
        tariff.CORRIGENDUM_66_2025,
        tariff.NOTIFICATION_74_2025,
    )
    for url in replaced:
        assert _official(url), url
    (adjustment,) = (a for a in tariff.DATA.adjustments if a.programme == "RODTEP")
    assert _official(adjustment.source)


def test_rodtep_half_rate_ends_when_the_rates_were_restored() -> None:
    """Notification 60/2025-26 (23.02.2026) halved rates and caps outside chapters 1-24;
    Notification 66/2025-26, as corrected on 23.03.2026, restored them from 23.03.2026."""
    rate = tariff.DATA.incentive_rates
    (before,) = rate("29141100", date(2026, 2, 22))
    (first,) = rate("29141100", date(2026, 2, 23))
    (last,) = rate("29141100", date(2026, 3, 22))
    (restored,) = rate("29141100", date(2026, 3, 23))
    assert before.rate_pct == Decimal("0.7")
    assert first.rate_pct == last.rate_pct == Decimal("0.35")
    assert restored.rate_pct == Decimal("0.7")
    assert restored.verified is True
    # Caps halve with the rate inside the window, not after it.
    (lldpe_in,) = rate("39011010", date(2026, 3, 22))
    (lldpe_after,) = rate("39011010", date(2026, 3, 23))
    assert (lldpe_in.cap_amount, lldpe_after.cap_amount) == (Decimal("0.5"), Decimal("1"))


def test_chapters_1_to_24_keep_the_full_rate_inside_the_window() -> None:
    (shrimp,) = tariff.DATA.incentive_rates("03061720", date(2026, 3, 1))
    assert (shrimp.rate_pct, shrimp.cap_amount) == (Decimal("3"), Decimal("42"))


def test_the_half_rate_limit_stays_unverified() -> None:
    (adjustment,) = (a for a in tariff.DATA.adjustments if a.programme == "RODTEP")
    assert adjustment.verified is False
    assert (adjustment.valid_from, adjustment.valid_to) == (date(2026, 2, 23), date(2026, 3, 22))
    assert adjustment.factor == Decimal("0.5")
    assert frozenset(range(1, 25)) <= adjustment.excluded_chapters
