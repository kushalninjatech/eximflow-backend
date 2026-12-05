"""Deadline arithmetic: pack `Deadline` rules and advance-filing cut-offs (ADR 0280)."""

from __future__ import annotations

import calendar
from datetime import date, datetime, time, timedelta
from zoneinfo import ZoneInfo

from app.packs.facts import DayCount, Deadline, FilingDeadline
from app.services.calendars.business_days import CountryCalendar

_NAIVE: str = "datetime must be timezone-aware"


def _require_aware(value: datetime) -> None:
    if value.tzinfo is None or value.utcoffset() is None:
        raise ValueError(_NAIVE)


def _add_months(start: date, months: int) -> date:
    index = start.year * 12 + (start.month - 1) + months
    year, month = divmod(index, 12)
    month += 1
    return date(year, month, min(start.day, calendar.monthrange(year, month)[1]))


def _end_of_month(day: date) -> date:
    return day.replace(day=calendar.monthrange(day.year, day.month)[1])


def _day_of_month(day: date, day_of_month: int) -> date:
    return day.replace(day=min(day_of_month, calendar.monthrange(day.year, day.month)[1]))


def due_date(deadline: Deadline, start_on: date, calendar: CountryCalendar) -> date:
    """When a pack `Deadline` falls due: calendar or working days, or months (clamped to the
    month end), then optionally the end of, or a fixed day of, the month the period ends in.
    A fixed day is not moved off a non-working day."""
    if deadline.months is not None:
        due = _add_months(start_on, deadline.months)
        if deadline.day_of_month is not None:
            return _day_of_month(due, deadline.day_of_month)
    else:
        days = deadline.days
        assert days is not None  # Deadline guarantees days XOR months
        if deadline.day_count is DayCount.WORKING:
            due = calendar.add_business_days(start_on, days)
        else:
            due = start_on + timedelta(days=days)
    return _end_of_month(due) if deadline.end_of_month else due


def hours_before(event_at: datetime, hours: int) -> datetime:
    """`hours` of elapsed time before `event_at`, in the event's own zone (DST-correct)."""
    _require_aware(event_at)
    utc = event_at.astimezone(ZoneInfo("UTC")) - timedelta(hours=hours)
    return utc.astimezone(event_at.tzinfo)


def end_of_day(event_at: datetime, offset_days: int, tz: str) -> datetime:
    """23:59:59 local time in `tz`, `offset_days` (0 to -30) from the event's local day."""
    _require_aware(event_at)
    if not -30 <= offset_days <= 0:
        raise ValueError("offset_days is 0 to -30")
    zone = ZoneInfo(tz)
    day = event_at.astimezone(zone).date() + timedelta(days=offset_days)
    return datetime.combine(day, time(23, 59, 59), tzinfo=zone)


def filing_due(deadline: FilingDeadline, event_at: datetime, port_tz: str) -> datetime:
    """The latest moment to file, as an aware datetime in the port's time zone."""
    _require_aware(event_at)
    zone = ZoneInfo(port_tz)
    if deadline.hours_before is not None:
        return hours_before(event_at, deadline.hours_before).astimezone(zone)
    offset = deadline.end_of_day_offset
    assert offset is not None  # FilingDeadline guarantees hours XOR end of day
    return end_of_day(event_at, offset, port_tz)
