"""Date order rules for shipments, documents and LCs (UCP 600 art. 14(c))."""

from __future__ import annotations

from datetime import UTC, date, datetime, timedelta, timezone

import pytest

from app.validators.codes import ValidationCode
from app.validators.dates import (
    UCP600_PRESENTATION_DAYS,
    check_etd_eta,
    check_issue_before_shipment,
    check_lc_dates,
    check_presentation,
    check_shipment_within_lc,
    presentation_deadline,
)

D = date(2026, 3, 10)


@pytest.mark.parametrize("days", [0, 1, 30, 365])
def test_etd_before_or_on_eta(days: int) -> None:
    assert check_etd_eta(D, D + timedelta(days=days)).ok


@pytest.mark.parametrize("days", [1, 2, 40])
def test_etd_after_eta(days: int) -> None:
    r = check_etd_eta(D + timedelta(days=days), D)
    assert r.code is ValidationCode.ETD_AFTER_ETA
    assert D.isoformat() in (r.message or "")


def test_datetimes_compare_exactly() -> None:
    etd = datetime(2026, 3, 10, 18, 0, tzinfo=UTC)
    assert check_etd_eta(etd, etd + timedelta(hours=1)).ok
    assert not check_etd_eta(etd, etd - timedelta(minutes=1)).ok


def test_aware_datetimes_in_other_zones() -> None:
    ist = timezone(timedelta(hours=5, minutes=30))
    etd = datetime(2026, 3, 10, 23, 0, tzinfo=ist)  # 17:30 UTC
    eta = datetime(2026, 3, 10, 18, 0, tzinfo=UTC)
    assert check_etd_eta(etd, eta).ok


def test_mixed_date_and_datetime_compare_calendar_days() -> None:
    assert check_etd_eta(datetime(2026, 3, 10, 23, 59, tzinfo=UTC), D).ok
    assert not check_etd_eta(datetime(2026, 3, 11, 0, 1, tzinfo=UTC), D).ok


def test_naive_datetimes_refused() -> None:
    with pytest.raises(ValueError, match="timezone-aware"):
        check_etd_eta(datetime(2026, 3, 10), D)  # noqa: DTZ001
    with pytest.raises(ValueError, match="timezone-aware"):
        check_presentation(shipped=datetime(2026, 3, 10), presented=D, expiry=D)  # noqa: DTZ001


@pytest.mark.parametrize(("issued", "ok"), [(D - timedelta(days=5), True), (D, True), (D + timedelta(days=1), False)])  # fmt: skip
def test_issue_before_shipment(issued: date, ok: bool) -> None:
    r = check_issue_before_shipment(issued, D)
    assert r.ok is ok
    if not ok:
        assert r.code is ValidationCode.ISSUE_AFTER_SHIPMENT


def test_lc_internal_consistency() -> None:
    assert check_lc_dates(
        expiry=D, latest_shipment=D - timedelta(days=21), issued=D - timedelta(days=60)
    ).ok
    assert check_lc_dates(expiry=D).ok
    assert check_lc_dates(expiry=D, latest_shipment=D).ok
    r = check_lc_dates(expiry=D, latest_shipment=D + timedelta(days=1))
    assert r.code is ValidationCode.LC_SHIPMENT_AFTER_EXPIRY
    r = check_lc_dates(expiry=D, latest_shipment=D - timedelta(days=5), issued=D)
    assert r.code is ValidationCode.LC_ISSUE_AFTER_SHIPMENT
    both = check_lc_dates(
        expiry=D, latest_shipment=D + timedelta(days=5), issued=D + timedelta(days=9)
    )
    assert both.codes == (
        ValidationCode.LC_SHIPMENT_AFTER_EXPIRY,
        ValidationCode.LC_ISSUE_AFTER_SHIPMENT,
    )


def test_shipment_within_lc() -> None:
    assert check_shipment_within_lc(D, D).ok
    assert check_shipment_within_lc(D - timedelta(days=1), D).ok
    assert (
        check_shipment_within_lc(D + timedelta(days=1), D).code
        is ValidationCode.SHIPMENT_AFTER_LC_LATEST
    )


SHIP = date(2026, 5, 1)
EXPIRY = date(2026, 6, 30)


@pytest.mark.parametrize("days", range(0, UCP600_PRESENTATION_DAYS + 1))
def test_presentation_within_21_days(days: int) -> None:
    r = check_presentation(shipped=SHIP, presented=SHIP + timedelta(days=days), expiry=EXPIRY)
    assert r.ok
    assert r.value == SHIP + timedelta(days=21)


@pytest.mark.parametrize("days", [22, 23, 30, 59])
def test_presentation_late(days: int) -> None:
    r = check_presentation(shipped=SHIP, presented=SHIP + timedelta(days=days), expiry=EXPIRY)
    assert r.code is ValidationCode.PRESENTATION_LATE
    assert "2026-05-22" in (r.message or "")


def test_expiry_caps_the_deadline() -> None:
    expiry = SHIP + timedelta(days=10)
    assert presentation_deadline(SHIP, expiry) == expiry
    assert check_presentation(shipped=SHIP, presented=expiry, expiry=expiry).ok
    r = check_presentation(shipped=SHIP, presented=expiry + timedelta(days=1), expiry=expiry)
    assert r.code is ValidationCode.PRESENTATION_AFTER_EXPIRY


def test_custom_presentation_period() -> None:
    assert check_presentation(
        shipped=SHIP, presented=SHIP + timedelta(days=10), expiry=EXPIRY, period_days=10
    ).ok
    r = check_presentation(
        shipped=SHIP, presented=SHIP + timedelta(days=11), expiry=EXPIRY, period_days=10
    )
    assert r.code is ValidationCode.PRESENTATION_LATE


def test_presentation_before_shipment() -> None:
    r = check_presentation(shipped=SHIP, presented=SHIP - timedelta(days=1), expiry=EXPIRY)
    assert r.code is ValidationCode.PRESENTATION_BEFORE_SHIPMENT


def test_presentation_with_datetimes() -> None:
    r = check_presentation(
        shipped=datetime(2026, 5, 1, 22, 0, tzinfo=UTC),
        presented=datetime(2026, 5, 22, 9, 0, tzinfo=UTC),
        expiry=EXPIRY,
    )
    assert r.ok
    assert presentation_deadline(datetime(2026, 5, 1, 22, 0, tzinfo=UTC), EXPIRY) == date(
        2026, 5, 22
    )
