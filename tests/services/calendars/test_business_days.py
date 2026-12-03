from __future__ import annotations

from datetime import date, timedelta

import pytest
from hypothesis import given
from hypothesis import strategies as st

from app.packs.facts import HolidaySource, PackCalendar, Weekday, to_verify
from app.services.calendars import business_days
from app.services.calendars.business_days import calendar_for, calendar_from_pack


def _fact(
    weekend: tuple[Weekday, ...], country: str | None, sub: str | None = None
) -> PackCalendar:
    return PackCalendar(
        weekend=weekend,
        holiday_source=HolidaySource.PYTHON_HOLIDAYS,
        holiday_country=country,
        holiday_subdivision=sub,
        provenance=to_verify("https://pypi.org/project/holidays/", "test", what="synthetic"),
    )


def test_ac1_friday_saturday_weekend() -> None:
    cal = calendar_from_pack("SA", _fact((Weekday.FRI, Weekday.SAT), "SA"))
    assert cal.weekend == frozenset({4, 5})
    assert cal.calendar_known
    assert not cal.is_business_day(date(2026, 12, 4))  # Friday
    assert not cal.is_business_day(date(2026, 12, 5))  # Saturday
    assert cal.is_business_day(date(2026, 12, 6))  # Sunday


def test_ac1_through_the_pack_registry(monkeypatch: pytest.MonkeyPatch) -> None:
    class _Pack:
        def calendar_on(self, on: date) -> PackCalendar:
            return _fact((Weekday.FRI, Weekday.SAT), "SA")

    monkeypatch.setattr(business_days, "get_pack", lambda code: _Pack())
    cal = calendar_for("sa", date(2026, 12, 3))
    assert cal.country == "SA"
    assert not cal.is_business_day(date(2026, 12, 4))


def test_ac2_us_federal_holiday_skipped() -> None:
    cal = calendar_for("US", date(2026, 11, 20))
    assert cal.calendar_known
    assert cal.holiday_name(date(2026, 11, 26)) == "Thanksgiving Day"
    assert cal.add_business_days(date(2026, 11, 20), 10) == date(2026, 12, 7)


def test_ac3_unknown_calendar_defaults() -> None:
    cal = calendar_for("ZZ", date(2026, 12, 3))
    assert not cal.calendar_known
    assert cal.weekend == frozenset({5, 6})
    assert cal.holiday_country is None
    assert cal.is_business_day(date(2026, 12, 25))
    none = calendar_from_pack("US", None)
    assert not none.calendar_known
    assert none.holiday_name(date(2026, 11, 26)) is None


def test_ac6_overrides() -> None:
    day = date(2026, 12, 3)  # a Thursday
    cal = calendar_for("US", day, extra_holidays=frozenset({day}))
    assert not cal.is_business_day(day)
    assert cal.holiday_name(day) == "Workspace holiday"
    thanksgiving = date(2026, 11, 26)
    cal = calendar_for("US", day, removed_holidays=frozenset({thanksgiving}))
    assert cal.is_business_day(thanksgiving)
    assert cal.holiday_name(thanksgiving) is None
    assert cal.add_business_days(date(2026, 11, 20), 10) == date(2026, 12, 4)


def test_member_state_and_subdivision() -> None:
    de = calendar_for("DE", date(2026, 12, 3))
    assert de.holiday_country == "DE"
    assert not de.is_business_day(date(2026, 10, 3))  # German Unity Day
    xi = calendar_for("XI", date(2026, 12, 3))
    assert (xi.holiday_country, xi.holiday_subdivision) == ("GB", "NIR")
    assert xi.holiday_name(date(2026, 7, 13)) is not None  # Battle of the Boyne (substitute)


def test_zero_rolls_forward_and_negative_is_refused() -> None:
    cal = calendar_for("US", date(2026, 11, 20))
    assert cal.add_business_days(date(2026, 11, 21), 0) == date(2026, 11, 23)
    assert cal.add_business_days(date(2026, 11, 20), 0) == date(2026, 11, 20)
    assert cal.add_business_days(date(2026, 11, 21), 1) == date(2026, 11, 23)
    with pytest.raises(ValueError, match="negative"):
        cal.add_business_days(date(2026, 11, 20), -1)


def test_business_days_between_signs() -> None:
    cal = calendar_for("US", date(2026, 11, 20))
    assert cal.business_days_between(date(2026, 11, 20), date(2026, 12, 7)) == 10
    assert cal.business_days_between(date(2026, 12, 7), date(2026, 11, 20)) == -10
    assert cal.business_days_between(date(2026, 11, 20), date(2026, 11, 20)) == 0


@given(st.dates(min_value=date(2020, 1, 1), max_value=date(2030, 12, 31)), st.integers(0, 60))
def test_property_result_is_a_business_day(start: date, n: int) -> None:
    cal = calendar_for("IN", start)
    assert cal.is_business_day(cal.add_business_days(start, n))


@given(st.dates(min_value=date(2020, 1, 1), max_value=date(2030, 12, 31)), st.integers(0, 60))
def test_property_between_inverts_add(start: date, n: int) -> None:
    cal = calendar_for("US", start)
    if not cal.is_business_day(start):
        start += timedelta(days=1)
        while not cal.is_business_day(start):
            start += timedelta(days=1)
    assert cal.business_days_between(start, cal.add_business_days(start, n)) == n


def test_holiday_names_are_english() -> None:
    assert calendar_for("GR", date(2026, 12, 1)).holiday_name(date(2026, 12, 25)) == "Christmas Day"
    assert calendar_for("DE", date(2026, 12, 1)).holiday_name(date(2026, 12, 25)) == "Christmas Day"
    assert calendar_for("FR", date(2026, 12, 1)).holiday_name(date(2026, 12, 25)) == "Christmas Day"


def test_unsupported_holiday_country_is_reported_not_silent() -> None:
    cal = calendar_from_pack("EU", _fact((Weekday.SAT, Weekday.SUN), None))
    assert cal.calendar_known
    assert not cal.holidays_known
    wrong_sub = calendar_from_pack("GB", _fact((Weekday.SAT, Weekday.SUN), "GB", "GB-ZZZ"))
    assert not wrong_sub.holidays_known
    assert calendar_for("US", date(2026, 12, 1)).holidays_known


def test_holiday_cache_is_read_only() -> None:
    held = business_days._load_holidays("US", None, 2026)
    assert held is not None
    with pytest.raises(TypeError):
        held[date(2026, 1, 2)] = "x"  # type: ignore[index]


def test_inventory_every_pack_calendar_resolves_holidays() -> None:
    from app.packs.eu.vat import MEMBER_STATES
    from app.packs.registry import list_packs

    codes = {p.code for p in list_packs()} | set(MEMBER_STATES) | {"XI"}
    codes -= {"_global", "EU"}  # the union pack is not a country; it is reported, not resolved
    assert not calendar_for("EU", date(2026, 12, 1)).holidays_known
    checked = 0
    for code in sorted(codes):
        cal = calendar_for(code, date(2026, 12, 1))
        if not cal.calendar_known:
            continue
        checked += 1
        assert cal.holidays_known, code
        assert business_days._load_holidays(
            cal.holiday_country or "", cal.holiday_subdivision, 2026
        ), code
    assert checked >= 28
