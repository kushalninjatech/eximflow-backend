"""Date order checks for shipments, documents and letters of credit.

LC presentation follows UCP 600 art. 14(c): documents must be presented no later than 21 calendar
days after the date of shipment (unless the credit states another period), and never after the
credit's expiry date. The art. 29(a) extension to the next banking day needs the issuing bank's
calendar and is left to the caller (pass the extended expiry).

Comparisons accept `date` or timezone-aware `datetime`. Mixing a datetime with a date compares
calendar dates; naive datetimes are refused (Hard rule 8: times are UTC-aware).
"""

from __future__ import annotations

from datetime import date, datetime, timedelta
from typing import Final

from app.validators.codes import ValidationCode
from app.validators.result import Issue, Result, failed, issue, passed

UCP600_PRESENTATION_DAYS: Final[int] = 21

type DateLike = date | datetime


def _check_aware(*values: DateLike | None) -> None:
    for v in values:
        if isinstance(v, datetime) and v.tzinfo is None:
            raise ValueError("datetimes must be timezone-aware (UTC)")


def _before_or_equal(a: DateLike, b: DateLike) -> bool:
    _check_aware(a, b)
    if isinstance(a, datetime) and isinstance(b, datetime):
        return a <= b
    da = a.date() if isinstance(a, datetime) else a
    db = b.date() if isinstance(b, datetime) else b
    return da <= db


def _day(v: DateLike) -> str:
    return (v.date() if isinstance(v, datetime) else v).isoformat()


def check_etd_eta(etd: DateLike, eta: DateLike) -> Result[tuple[DateLike, DateLike]]:
    """Estimated (or actual) departure must not be after arrival."""
    if not _before_or_equal(etd, eta):
        return failed(ValidationCode.ETD_AFTER_ETA, (etd, eta), etd=_day(etd), eta=_day(eta))
    return passed((etd, eta))


def check_issue_before_shipment(
    issued: DateLike, shipped: DateLike
) -> Result[tuple[DateLike, DateLike]]:
    """A document dated before or on the shipment date (e.g. invoice vs on-board date)."""
    if not _before_or_equal(issued, shipped):
        return failed(
            ValidationCode.ISSUE_AFTER_SHIPMENT,
            (issued, shipped),
            issued=_day(issued),
            shipped=_day(shipped),
        )
    return passed((issued, shipped))


def check_lc_dates(
    *,
    expiry: date,
    latest_shipment: date | None = None,
    issued: date | None = None,
) -> Result[date]:
    """Internal consistency of an LC: issue ≤ latest shipment ≤ expiry."""
    issues: list[Issue] = []
    if latest_shipment is not None and not _before_or_equal(latest_shipment, expiry):
        issues.append(
            issue(
                ValidationCode.LC_SHIPMENT_AFTER_EXPIRY,
                latest=_day(latest_shipment),
                expiry=_day(expiry),
            )
        )
    if (
        issued is not None
        and latest_shipment is not None
        and not _before_or_equal(issued, latest_shipment)
    ):
        issues.append(
            issue(
                ValidationCode.LC_ISSUE_AFTER_SHIPMENT,
                issued=_day(issued),
                latest=_day(latest_shipment),
            )
        )
    return Result(value=expiry, issues=tuple(issues))


def check_shipment_within_lc(shipped: DateLike, latest_shipment: date) -> Result[DateLike]:
    if not _before_or_equal(shipped, latest_shipment):
        return failed(
            ValidationCode.SHIPMENT_AFTER_LC_LATEST,
            shipped,
            shipped=_day(shipped),
            latest=_day(latest_shipment),
        )
    return passed(shipped)


def presentation_deadline(
    shipped: DateLike, expiry: date, period_days: int = UCP600_PRESENTATION_DAYS
) -> date:
    """The last day documents may be presented: min(shipment + period, expiry)."""
    ship_day = shipped.date() if isinstance(shipped, datetime) else shipped
    return min(ship_day + timedelta(days=period_days), expiry)


def check_presentation(
    *,
    shipped: DateLike,
    presented: DateLike,
    expiry: date,
    period_days: int = UCP600_PRESENTATION_DAYS,
) -> Result[date]:
    """Presentation within the period after shipment and not after expiry (UCP 600 14(c))."""
    _check_aware(shipped, presented)
    ship_day = shipped.date() if isinstance(shipped, datetime) else shipped
    pres_day = presented.date() if isinstance(presented, datetime) else presented
    deadline = presentation_deadline(ship_day, expiry, period_days)
    issues: list[Issue] = []
    if pres_day < ship_day:
        issues.append(
            issue(
                ValidationCode.PRESENTATION_BEFORE_SHIPMENT,
                presented=_day(pres_day),
                shipped=_day(ship_day),
            )
        )
    if pres_day > expiry:
        issues.append(
            issue(
                ValidationCode.PRESENTATION_AFTER_EXPIRY,
                presented=_day(pres_day),
                expiry=_day(expiry),
            )
        )
    elif pres_day > ship_day + timedelta(days=period_days):
        issues.append(
            issue(
                ValidationCode.PRESENTATION_LATE,
                presented=_day(pres_day),
                deadline=_day(deadline),
                days=period_days,
            )
        )
    return Result(value=deadline, issues=tuple(issues))
