"""`WorkspaceCalendars` (#35): the library calendar with a workspace's overrides, against a fake
repository (no database)."""

from __future__ import annotations

from collections.abc import Sequence
from dataclasses import dataclass
from datetime import date

from app.services.calendars import calendar_for
from app.services.calendars.workspace import OverrideRow, WorkspaceCalendars


@dataclass
class Row:
    day: date
    kind: str
    subdivision: str | None = None


class FakeOverrides:
    def __init__(self, rows: dict[str, list[Row]]) -> None:
        self.rows = rows
        self.asked: list[str] = []

    async def live_for(self, country: str) -> Sequence[OverrideRow]:
        self.asked.append(country)
        return self.rows.get(country, [])


ON = date(2027, 3, 1)


async def test_ac7_workspace_calendar() -> None:
    fake = FakeOverrides({"US": [Row(date(2027, 3, 10), "add"), Row(date(2027, 7, 5), "remove")]})
    cal = await WorkspaceCalendars(fake).for_country("us", ON)
    assert fake.asked == ["US"]
    assert cal.country == "US"
    assert cal.extra_holidays == {date(2027, 3, 10)}
    assert cal.removed_holidays == {date(2027, 7, 5)}
    assert cal.calendar_known
    # the added day is skipped, the library calendar is otherwise untouched
    assert cal.add_business_days(date(2027, 3, 9), 1) == date(2027, 3, 11)
    assert calendar_for("US", ON).add_business_days(date(2027, 3, 9), 1) == date(2027, 3, 10)
    assert cal.holiday_name(date(2027, 3, 10)) == "Workspace holiday"


async def test_remove_makes_a_library_holiday_a_business_day() -> None:
    xmas = date(2026, 12, 25)  # a Friday
    base = calendar_for("US", xmas)
    assert not base.is_business_day(xmas)
    cal = await WorkspaceCalendars(FakeOverrides({"US": [Row(xmas, "remove")]})).for_country(
        "US", xmas
    )
    assert cal.is_business_day(xmas)
    assert cal.add_business_days(date(2026, 12, 24), 1) == xmas


async def test_no_overrides_equals_the_library_calendar() -> None:
    cal = await WorkspaceCalendars(FakeOverrides({})).for_country("AE", ON)
    assert cal == calendar_for("AE", ON)


async def test_other_country_overrides_are_not_applied() -> None:
    fake = FakeOverrides({"AE": [Row(date(2027, 3, 10), "add")]})
    cal = await WorkspaceCalendars(fake).for_country("US", ON)
    assert cal.extra_holidays == frozenset()


async def test_unknown_country_gets_the_global_calendar_with_overrides() -> None:
    fake = FakeOverrides({"ZZ": [Row(date(2027, 3, 10), "add")]})
    cal = await WorkspaceCalendars(fake).for_country("ZZ", ON)
    assert not cal.calendar_known
    assert not cal.is_business_day(date(2027, 3, 10))


async def test_moon_sighted_holiday_moved_by_one_day() -> None:
    """The library estimates Eid al-Fitr 2027 on 9-11 March (AE); the moon is sighted a day
    later: the workspace removes the 9th and adds the 12th. Dates stay local calendar dates."""
    base = calendar_for("AE", ON)
    assert [base.holiday_name(date(2027, 3, d)) is not None for d in (9, 10, 11, 12)] == [
        True,
        True,
        True,
        False,
    ]
    fake = FakeOverrides({"AE": [Row(date(2027, 3, 9), "remove"), Row(date(2027, 3, 12), "add")]})
    cal = await WorkspaceCalendars(fake).for_country("AE", ON)
    assert cal.is_business_day(date(2027, 3, 9))
    assert not cal.is_business_day(date(2027, 3, 12))
    assert cal.add_business_days(date(2027, 3, 8), 1) == date(2027, 3, 9)
    # 12th is added, 13th-14th are the AE weekend: the next business day is Monday 15th
    assert cal.add_business_days(date(2027, 3, 11), 1) == date(2027, 3, 15)


async def test_subdivision_override_applies_only_to_that_subdivision() -> None:
    fake = FakeOverrides(
        {"GB": [Row(date(2027, 3, 10), "add", "NIR"), Row(date(2027, 3, 11), "add", "SCT")]}
    )
    cal = await WorkspaceCalendars(fake).for_country("GB", ON)  # the GB pack uses ENG
    assert cal.extra_holidays == frozenset()
    fake = FakeOverrides({"GB": [Row(date(2027, 3, 10), "add", "GB-ENG")]})
    assert (await WorkspaceCalendars(fake).for_country("GB", ON)).extra_holidays == {
        date(2027, 3, 10)
    }
