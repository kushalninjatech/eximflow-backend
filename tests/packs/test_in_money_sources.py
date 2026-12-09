"""India money sources (#347): official sources for the banking, realisation and incentive data,
and the dated corrections the official texts require."""

from __future__ import annotations

from datetime import date
from decimal import Decimal
from urllib.parse import urlparse

from app.packs.in_ import programmes, remittance, tariff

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
        tariff.NOTIFICATION_10_2025_CHANGES,
        tariff.NOTIFICATION_15_2026_CHANGES,
        programmes.ROSCTL_2026,
    )
    for url in replaced:
        assert _official(url), url
    (adjustment,) = (a for a in tariff.DATA.adjustments if a.programme == "RODTEP")
    assert _official(adjustment.source)
    assert programmes.ROSCTL_2026 in programmes.ROSCTL.sources
    # Still unverified, with what is open said in the note.
    assert programmes.ROSCTL.verified is False
    assert programmes.ROSCTL.verify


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


def test_rice_lines_renumbered_from_2025_05_01() -> None:
    """Notification 10/2025-26: 10063010/20/90 "Omitted" w.e.f. 01.05.2025, replaced by
    10063011/12/19 and 10063091/92/99 at 0.9%."""
    rate = tariff.DATA.incentive_rates
    for old in ("10063010", "10063020", "10063090"):
        (last,) = rate(old, date(2025, 4, 30))
        assert last.rate_pct == Decimal("0.9")
        assert rate(old, date(2025, 5, 1)) == ()
    for new in ("10063011", "10063012", "10063019", "10063091", "10063092", "10063099"):
        assert rate(new, date(2025, 4, 30)) == ()
        (first,) = rate(new, date(2025, 5, 1))
        assert first.rate_pct == Decimal("0.9")
        assert first.cap_amount is None
        assert _official(first.sources[0])


def test_other_sample_lines_keep_their_2024_rates() -> None:
    """Lines not listed in Notifications 10/2025-26 or 15/2026-27 keep the Appendix 4R (2024) rate."""
    (cumin,) = tariff.DATA.incentive_rates("09093129", date(2026, 12, 1))
    (shrimp,) = tariff.DATA.incentive_rates("03061720", date(2026, 5, 1))
    assert (cumin.rate_pct, cumin.valid_from) == (Decimal("1"), date(2024, 10, 10))
    assert (shrimp.rate_pct, shrimp.cap_amount) == (Decimal("3"), Decimal("42"))


def test_irm_ad_codes_are_up_to_seven_letters_or_digits() -> None:
    """eBRC spec v1.3 §4.1/§4.3: remittanceAdCode / irmAdCode "7 String" is a maximum; its samples
    carry "06037", "DR4", "H6", "N78". The 14-digit customs form is unchanged."""
    pattern = remittance.REMITTANCE.branch_code_pattern
    for code in ("DR4", "H6", "N78", "06037", "1234567"):
        assert pattern.fullmatch(code), code
    for code in ("12345678", "ABCDEFGH", "", "dr4", "12-4"):
        assert not pattern.fullmatch(code), code
    assert pattern.fullmatch("12345678901234")
    assert not pattern.fullmatch("1234567890123")
