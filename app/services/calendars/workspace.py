"""A workspace's calendar: the country's library calendar plus the workspace's overrides (#35).

Every deadline consumer builds its calendar through `WorkspaceCalendars.for_country`, so one
override changes every deadline of that workspace. Dates are local calendar dates: an override
is a date in the country, never an instant, so no time zone is involved.
"""

from __future__ import annotations

from collections.abc import Sequence
from datetime import date
from typing import Protocol

from app.services.calendars.business_days import CountryCalendar, calendar_for

ADD = "add"
REMOVE = "remove"


class OverrideRow(Protocol):
    @property
    def subdivision(self) -> str | None: ...
    @property
    def day(self) -> date: ...
    @property
    def kind(self) -> str: ...


class OverrideSource(Protocol):
    """The live overrides of one country (`HolidayOverrideRepository` satisfies it)."""

    async def live_for(self, country: str) -> Sequence[OverrideRow]: ...


def subdivision_suffix(subdivision: str) -> str:
    """`GB-NIR` and `NIR` both give `NIR`."""
    return subdivision.rsplit("-", 1)[-1]


def applies(subdivision: str | None, calendar: CountryCalendar) -> bool:
    """A country-wide override (no subdivision) always applies; a subdivision one only to the
    calendar of that subdivision (stored as `GB-NIR`; `NIR` is read the same)."""
    if subdivision is None:
        return True
    own = calendar.holiday_subdivision
    return own is not None and subdivision_suffix(subdivision) == own


def apply_overrides(base: CountryCalendar, rows: Sequence[OverrideRow]) -> CountryCalendar:
    mine = [r for r in rows if applies(r.subdivision, base)]
    extra = frozenset(r.day for r in mine if r.kind == ADD)
    removed = frozenset(r.day for r in mine if r.kind == REMOVE)
    return CountryCalendar(
        country=base.country,
        weekend=base.weekend,
        holiday_country=base.holiday_country,
        holiday_subdivision=base.holiday_subdivision,
        calendar_known=base.calendar_known,
        extra_holidays=base.extra_holidays | extra,
        removed_holidays=base.removed_holidays | removed,
        holidays_known=base.holidays_known,
        holiday_categories=base.holiday_categories,
    )


class WorkspaceCalendars:
    def __init__(self, overrides: OverrideSource) -> None:
        self._overrides = overrides

    async def for_country(self, country: str, on: date) -> CountryCalendar:
        """The calendar of `country` in force on `on`, with this workspace's overrides applied."""
        code = country.strip().upper()
        base = calendar_for(code, on)
        return apply_overrides(base, await self._overrides.live_for(code))
