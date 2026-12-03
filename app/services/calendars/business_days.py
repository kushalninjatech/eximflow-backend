"""Business-day arithmetic for one country, from its pack's calendar fact (ADR 0280).

The pack states only the weekend and where the public holidays come from (ADR 0230); the dates
come from the `holidays` package and the arithmetic lives here. Pure: callers pass dates.
"""

from __future__ import annotations

from dataclasses import dataclass
from datetime import date, timedelta
from functools import lru_cache
from typing import Final

import holidays

from app.packs.facts import PackCalendar, Weekday
from app.packs.registry import get_pack

_WEEKDAY_NUMBER: Final = {
    Weekday.MON: 0,
    Weekday.TUE: 1,
    Weekday.WED: 2,
    Weekday.THU: 3,
    Weekday.FRI: 4,
    Weekday.SAT: 5,
    Weekday.SUN: 6,
}
_DEFAULT_WEEKEND: Final = frozenset({5, 6})
_ONE_DAY: Final = timedelta(days=1)


@lru_cache(maxsize=512)
def _holidays_of(country: str, subdivision: str | None, year: int) -> dict[date, str]:
    """Public holidays of one year. A country the package lacks has none (never an error)."""
    try:
        found = holidays.country_holidays(country, subdiv=subdivision, years=year)
    except (NotImplementedError, KeyError):
        return {}
    return dict(found.items())


@dataclass(frozen=True)
class CountryCalendar:
    country: str  # ISO alpha-2 the calendar is for
    weekend: frozenset[int]  # Python weekday numbers (Mon=0)
    holiday_country: str | None
    holiday_subdivision: str | None  # the `holidays` code, e.g. "NIR" for ISO "GB-NIR"
    calendar_known: bool  # False when the pack has no calendar row in force
    extra_holidays: frozenset[date] = frozenset()
    removed_holidays: frozenset[date] = frozenset()

    def holiday_name(self, day: date) -> str | None:
        """The public holiday's name on `day`, honouring the overrides; None if there is none.
        An `extra_holidays` date with no public holiday is named "Workspace holiday"."""
        if day in self.removed_holidays:
            return None
        if self.holiday_country is not None:
            name = _holidays_of(self.holiday_country, self.holiday_subdivision, day.year).get(day)
            if name is not None:
                return name
        return "Workspace holiday" if day in self.extra_holidays else None

    def is_business_day(self, day: date) -> bool:
        return day.weekday() not in self.weekend and self.holiday_name(day) is None

    def add_business_days(self, start: date, n: int) -> date:
        """`n` business days after `start` (n >= 0). n=0 rolls forward to a business day."""
        if n < 0:
            raise ValueError("n is not negative")
        day = start
        if n == 0:
            while not self.is_business_day(day):
                day += _ONE_DAY
            return day
        remaining = n
        while remaining:
            day += _ONE_DAY
            if self.is_business_day(day):
                remaining -= 1
        return day

    def business_days_between(self, start: date, end: date) -> int:
        """Business days in (start, end]: the count `add_business_days` steps. Negative when
        `end` is before `start`."""
        if end < start:
            return -self.business_days_between(end, start)
        return sum(
            self.is_business_day(start + timedelta(days=i))
            for i in range(1, (end - start).days + 1)
        )


def calendar_from_pack(
    country: str,
    pack_calendar: PackCalendar | None,
    *,
    extra_holidays: frozenset[date] = frozenset(),
    removed_holidays: frozenset[date] = frozenset(),
) -> CountryCalendar:
    """Build a calendar from a pack's calendar fact; None means "no row": Sat-Sun, no holidays."""
    code = country.strip().upper()
    if pack_calendar is None:
        return CountryCalendar(
            country=code,
            weekend=_DEFAULT_WEEKEND,
            holiday_country=None,
            holiday_subdivision=None,
            calendar_known=False,
            extra_holidays=extra_holidays,
            removed_holidays=removed_holidays,
        )
    sub = pack_calendar.holiday_subdivision
    return CountryCalendar(
        country=code,
        weekend=frozenset(_WEEKDAY_NUMBER[d] for d in pack_calendar.weekend),
        holiday_country=pack_calendar.holiday_country or code,
        holiday_subdivision=sub.split("-", 1)[1] if sub else None,
        calendar_known=True,
        extra_holidays=extra_holidays,
        removed_holidays=removed_holidays,
    )


def calendar_for(
    country: str,
    on: date,
    *,
    extra_holidays: frozenset[date] = frozenset(),
    removed_holidays: frozenset[date] = frozenset(),
) -> CountryCalendar:
    """The calendar of `country`'s pack in force on `on`. Never raises for an unknown country:
    it gets the `_global` pack, which has no calendar row (`calendar_known=False`)."""
    return calendar_from_pack(
        country,
        get_pack(country).calendar_on(on),
        extra_holidays=extra_holidays,
        removed_holidays=removed_holidays,
    )
