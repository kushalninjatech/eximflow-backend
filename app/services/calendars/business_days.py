"""Business-day arithmetic for one country, from its pack's calendar fact (ADR 0280).

The pack states the weekend, where the public holidays come from (ADR 0230), and dates the
`holidays` package lacks (#970); the other dates come from the package and the arithmetic lives
here. Pure: callers pass dates.
"""

from __future__ import annotations

from collections.abc import Mapping
from dataclasses import dataclass, field, replace
from datetime import date, timedelta
from functools import lru_cache
from types import MappingProxyType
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


_PROBE_YEAR: Final = 2026  # any year: support is per country, not per year
_HOLIDAY_LANGUAGE: Final = "en_US"  # holiday names are English; the package falls back to the
# country's own language where it has no en_US (ADR 0280)


@lru_cache(maxsize=512)
def _load_holidays(
    country: str, subdivision: str | None, year: int, categories: tuple[str, ...] = ()
) -> Mapping[date, str] | None:
    """Holidays of one year (read-only, shared by the cache), or None when the package does not
    support the country, subdivision or category. No categories: the package default."""
    try:
        found = holidays.country_holidays(
            country,
            subdiv=subdivision,
            years=year,
            language=_HOLIDAY_LANGUAGE,
            categories=categories or None,
        )
    except (NotImplementedError, KeyError, ValueError):
        return None
    return MappingProxyType(dict(found.items()))


def holidays_supported(
    country: str, subdivision: str | None, categories: tuple[str, ...] = ()
) -> bool:
    """True when the `holidays` package can answer for this country, subdivision and categories."""
    return _load_holidays(country, subdivision, _PROBE_YEAR, categories) is not None


@dataclass(frozen=True)
class CountryCalendar:
    country: str  # ISO alpha-2 the calendar is for
    weekend: frozenset[int]  # Python weekday numbers (Mon=0)
    holiday_country: str | None
    holiday_subdivision: str | None  # the `holidays` code, e.g. "NIR" for ISO "GB-NIR"
    calendar_known: bool  # False when the pack has no calendar row in force
    extra_holidays: frozenset[date] = frozenset()
    removed_holidays: frozenset[date] = frozenset()
    # False when the pack names a holiday country or subdivision the `holidays` package cannot
    # answer for: the weekend is right but public holidays are unknown (ADR 0280 section 4).
    holidays_known: bool = True
    # `holidays` package categories to read; () = the package default (#818)
    holiday_categories: tuple[str, ...] = ()
    # Dates the pack adds to the package's (#970) and swapped working days
    pack_holidays: Mapping[date, str] = field(
        default_factory=lambda: MappingProxyType({}), hash=False
    )
    pack_working_days: frozenset[date] = frozenset()

    def holidays_known_in(self, year: int) -> bool:
        """True when the pack lists a holiday in `year` or the package has dates for it."""
        if not self.calendar_known:
            return False
        if any(d.year == year for d in self.pack_holidays):
            return True
        if self.holiday_country is None:
            return False
        found = _load_holidays(
            self.holiday_country, self.holiday_subdivision, year, self.holiday_categories
        )
        return bool(found)  # None (unsupported) and {} (no dates for the year) are both False

    def holiday_name(self, day: date) -> str | None:
        """The public holiday's name on `day`, honouring the overrides; None if there is none.
        The package's name wins over the pack's; an `extra_holidays` date with no public holiday
        is named "Workspace holiday"."""
        if day in self.removed_holidays:
            return None
        if self.holiday_country is not None:
            year_holidays = _load_holidays(
                self.holiday_country, self.holiday_subdivision, day.year, self.holiday_categories
            )
            name = year_holidays.get(day) if year_holidays is not None else None
            if name is not None:
                return name
        pack_name = self.pack_holidays.get(day)
        if pack_name is not None:
            return pack_name
        return "Workspace holiday" if day in self.extra_holidays else None

    def is_business_day(self, day: date) -> bool:
        """Precedence: workspace extra holiday, workspace removal, pack working day, then the
        package or pack holiday and the weekend."""
        if day in self.extra_holidays:
            return False
        if day in self.removed_holidays:
            return day.weekday() not in self.weekend
        if day in self.pack_working_days:
            return True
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
    year: int | None = None,
) -> CountryCalendar:
    """Build a calendar from a pack's calendar fact; None means "no row": Sat-Sun, no holidays.
    With `year`, `holidays_known` is for that year; without, the package's support for the
    country or the pack listing any holiday."""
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
    holiday_country = pack_calendar.holiday_country or code
    holiday_subdivision = sub.split("-", 1)[1] if sub else None
    calendar = CountryCalendar(
        country=code,
        weekend=frozenset(_WEEKDAY_NUMBER[d] for d in pack_calendar.weekend),
        holiday_country=holiday_country,
        holiday_subdivision=holiday_subdivision,
        calendar_known=True,
        extra_holidays=extra_holidays,
        removed_holidays=removed_holidays,
        holidays_known=False,
        holiday_categories=pack_calendar.holiday_categories,
        pack_holidays=MappingProxyType({h.day: h.name for h in pack_calendar.extra_holidays}),
        pack_working_days=frozenset(pack_calendar.extra_working_days),
    )
    if year is not None:
        known = calendar.holidays_known_in(year)
    else:
        known = bool(pack_calendar.extra_holidays) or holidays_supported(
            holiday_country, holiday_subdivision, pack_calendar.holiday_categories
        )
    return replace(calendar, holidays_known=known)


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
        year=on.year,
    )
