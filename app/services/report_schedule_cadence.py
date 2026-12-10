"""When a report schedule runs next (RPT-15, ADR 0393). Pure: no database, no clock.

A cadence is `daily`, `weekly` on ISO weekdays (1 = Monday … 7 = Sunday) or `monthly` on a day
1-28 or the last day (-1), at a local "HH:MM" in an IANA time zone. `next_run` answers the first
instant strictly after `after`, in UTC. Across a daylight-saving change the local wall time holds:
09:00 London is 09:00Z in January and 08:00Z in June. A local time the clocks skip (01:30 on the
spring-forward night) runs at the same distance past the change (02:30 summer time); a local time
that happens twice (the autumn night) runs at its first occurrence.
"""

from __future__ import annotations

import calendar
import re
from collections.abc import Mapping
from dataclasses import dataclass
from datetime import UTC, date, datetime, time, timedelta
from enum import StrEnum
from zoneinfo import ZoneInfo, ZoneInfoNotFoundError

_TIME = re.compile(r"^([01]\d|2[0-3]):([0-5]\d)$")
LAST_DAY = -1
MAX_DAY_OF_MONTH = 28
# A monthly cadence always matches within 31 days; a year bounds every search.
_SEARCH_DAYS = 400


class ScheduleFrequency(StrEnum):
    DAILY = "daily"
    WEEKLY = "weekly"
    MONTHLY = "monthly"


class CadenceError(ValueError):
    """A cadence that can't run: `field` names what is wrong (`weekdays`, `day_of_month`...)."""

    def __init__(self, field: str, message: str) -> None:
        super().__init__(message)
        self.field = field
        self.message = message


@dataclass(frozen=True, slots=True)
class Cadence:
    frequency: ScheduleFrequency
    time: time
    timezone: str
    weekdays: tuple[int, ...] = ()
    day_of_month: int | None = None

    @property
    def zone(self) -> ZoneInfo:
        return ZoneInfo(self.timezone)

    def as_json(self) -> dict[str, object]:
        """The stored and returned shape (the frontend's `ScheduleCadence`)."""
        return {
            "frequency": self.frequency.value,
            "weekdays": list(self.weekdays) if self.frequency is ScheduleFrequency.WEEKLY else None,
            "day_of_month": self.day_of_month,
            "time": self.time.strftime("%H:%M"),
            "timezone": self.timezone,
        }


def valid_timezone(name: str) -> bool:
    if not name or len(name) > 64:
        return False
    try:
        ZoneInfo(name)
    except (ZoneInfoNotFoundError, ValueError):
        return False
    return True


def parse_cadence(raw: Mapping[str, object]) -> Cadence:
    """Validate a cadence (`CadenceError` names the field). `weekdays` and `day_of_month` belong
    to their own frequency only; an empty or null value for another frequency is ignored."""
    try:
        frequency = ScheduleFrequency(str(raw.get("frequency")))
    except ValueError as exc:
        raise CadenceError("frequency", "Choose daily, weekly or monthly.") from exc
    match = _TIME.match(str(raw.get("time") or ""))
    if match is None:
        raise CadenceError("time", 'Give the time as "HH:MM" (24-hour clock).')
    at = time(int(match.group(1)), int(match.group(2)))
    zone = raw.get("timezone")
    if not isinstance(zone, str) or not valid_timezone(zone):
        raise CadenceError("timezone", "Choose a time zone such as Asia/Kolkata.")

    weekdays_raw = raw.get("weekdays")
    day_raw = raw.get("day_of_month")
    weekdays: tuple[int, ...] = ()
    day: int | None = None
    if frequency is ScheduleFrequency.WEEKLY:
        if not isinstance(weekdays_raw, list | tuple) or not weekdays_raw:
            raise CadenceError("weekdays", "A weekly schedule needs at least one weekday.")
        if any(type(d) is not int or not 1 <= d <= 7 for d in weekdays_raw):
            raise CadenceError("weekdays", "Weekdays are 1 (Monday) to 7 (Sunday).")
        weekdays = tuple(sorted({int(d) for d in weekdays_raw}))
    elif weekdays_raw:
        raise CadenceError("weekdays", "Only a weekly schedule has weekdays.")
    if frequency is ScheduleFrequency.MONTHLY:
        if (
            type(day_raw) is not int
            or day_raw == 0
            or not (day_raw == LAST_DAY or 1 <= day_raw <= MAX_DAY_OF_MONTH)
        ):
            raise CadenceError(
                "day_of_month", "Choose a day from 1 to 28, or the last day of the month."
            )
        day = day_raw
    elif day_raw is not None:
        raise CadenceError("day_of_month", "Only a monthly schedule has a day of the month.")
    return Cadence(frequency, at, zone, weekdays, day)


def _runs_on(cadence: Cadence, day: date) -> bool:
    if cadence.frequency is ScheduleFrequency.DAILY:
        return True
    if cadence.frequency is ScheduleFrequency.WEEKLY:
        return day.isoweekday() in cadence.weekdays
    wanted = cadence.day_of_month
    if wanted == LAST_DAY:
        return day.day == calendar.monthrange(day.year, day.month)[1]
    return day.day == wanted


def _instant(day: date, at: time, zone: ZoneInfo) -> datetime:
    """The UTC instant of a local wall time. `fold=0`: a repeated time is its first occurrence;
    a skipped time is read with the offset before the change, landing just past it."""
    return datetime.combine(day, at, tzinfo=zone).astimezone(UTC)


def next_run(cadence: Cadence, after: datetime) -> datetime:
    """The first run strictly after `after` (an aware datetime), in UTC."""
    if after.tzinfo is None:
        raise ValueError("after must be timezone-aware")
    zone = cadence.zone
    start = after.astimezone(zone).date() - timedelta(days=1)
    for offset in range(_SEARCH_DAYS):
        day = start + timedelta(days=offset)
        if not _runs_on(cadence, day):
            continue
        candidate = _instant(day, cadence.time, zone)
        if candidate > after:
            return candidate
    raise AssertionError("unreachable: every cadence runs within a year")  # pragma: no cover
