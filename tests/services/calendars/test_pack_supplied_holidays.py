"""Pack-supplied holidays and working days merged with the `holidays` package (#970)."""

from __future__ import annotations

from datetime import date

import pytest

from app.packs.facts import (
    HolidaySource,
    PackCalendar,
    PackHoliday,
    Weekday,
    to_verify,
)
from app.services.calendars import business_days
from app.services.calendars.business_days import calendar_for, calendar_from_pack
from app.services.calendars.workspace import ADD, REMOVE, apply_overrides

# The 25 dates of the 2027 Sri Lanka gazette (synthetic copy; names are test labels).
_LK_2027 = (
    (1, 15), (1, 22), (2, 4), (2, 20), (3, 6), (3, 10), (3, 22), (3, 26), (4, 13), (4, 14),
    (4, 20), (5, 1), (5, 17), (5, 19), (5, 20), (6, 18), (7, 18), (8, 15), (8, 16), (9, 15),
    (10, 15), (10, 28), (11, 13), (12, 13), (12, 25),
)  # fmt: skip
_LK_HOLIDAYS = tuple(PackHoliday(date(2027, m, d), f"LK holiday {m}-{d}") for m, d in _LK_2027)
_LK_HOLIDAYS = tuple(
    PackHoliday(h.day, "Duruthu Full Moon Poya Day") if h.day == date(2027, 1, 22) else h
    for h in _LK_HOLIDAYS
)


def _fact(
    country: str,
    *,
    holidays: tuple[PackHoliday, ...] = (),
    working: tuple[date, ...] = (),
) -> PackCalendar:
    return PackCalendar(
        weekend=(Weekday.SAT, Weekday.SUN),
        holiday_source=HolidaySource.PYTHON_HOLIDAYS,
        holiday_country=country,
        provenance=to_verify("https://example.test/gazette", what="synthetic"),
        extra_holidays=holidays,
        extra_working_days=working,
    )


def _patch_pack(monkeypatch: pytest.MonkeyPatch, fact: PackCalendar) -> None:
    class _Pack:
        def calendar_on(self, on: date) -> PackCalendar:
            return fact

    monkeypatch.setattr(business_days, "get_pack", lambda code: _Pack())


def test_ac2_pack_holiday_merged_with_package() -> None:
    boxing = PackHoliday(date(2026, 12, 28), "Boxing Day (substitute)")
    cal = calendar_from_pack("AU", _fact("AU", holidays=(boxing,)), year=2026)
    assert not cal.is_business_day(date(2026, 12, 28))
    assert cal.holiday_name(date(2026, 12, 28)) == "Boxing Day (substitute)"
    # the package also has 25 Dec: its name is returned even when the pack names it too
    both = _fact("AU", holidays=(PackHoliday(date(2026, 12, 25), "Pack Christmas"),))
    cal2 = calendar_from_pack("AU", both, year=2026)
    assert cal2.holiday_name(date(2026, 12, 25)) == "Christmas Day"
    assert not cal2.is_business_day(date(2026, 12, 25))


def test_ac3_lk_2027_poya_days_from_the_pack(monkeypatch: pytest.MonkeyPatch) -> None:
    _patch_pack(monkeypatch, _fact("LK"))
    bare = calendar_for("LK", date(2027, 1, 1))
    assert not bare.holidays_known
    assert bare.is_business_day(date(2027, 1, 22))  # today's bug, documented
    assert calendar_for("LK", date(2026, 6, 1)).holidays_known

    _patch_pack(monkeypatch, _fact("LK", holidays=_LK_HOLIDAYS))
    assert len(_LK_HOLIDAYS) == 25
    cal = calendar_for("LK", date(2027, 1, 1))
    assert cal.holidays_known
    assert not cal.is_business_day(date(2027, 1, 22))
    assert cal.add_business_days(date(2027, 1, 21), 1) == date(2027, 1, 25)
    assert calendar_for("LK", date(2026, 6, 1)).holidays_known


def test_ac4_my_national_days_from_the_pack() -> None:
    days = (date(2026, 1, 1), date(2026, 11, 9), date(2027, 10, 28))
    bare = calendar_from_pack("MY", _fact("MY"))
    for d in days:
        assert d.weekday() < 5
        assert bare.is_business_day(d)  # the package gap
    pack = _fact(
        "MY",
        holidays=(
            PackHoliday(days[0], "New Year's Day"),
            PackHoliday(days[1], "Deepavali (observed)"),
            PackHoliday(days[2], "Deepavali"),
        ),
    )
    cal = calendar_from_pack("MY", pack)
    for d in days:
        assert not cal.is_business_day(d)


def test_ac5_swapped_working_saturday() -> None:
    cal = calendar_from_pack("VN", _fact("VN", working=(date(2027, 1, 9),)))
    assert date(2027, 1, 9).weekday() == 5
    assert cal.is_business_day(date(2027, 1, 9))
    assert cal.business_days_between(date(2027, 1, 8), date(2027, 1, 11)) == 2
    # a working day on a package holiday is a business day
    hol = calendar_from_pack("US", _fact("US", working=(date(2026, 12, 25),)))
    assert hol.is_business_day(date(2026, 12, 25))


def test_ac6_holidays_known_per_year(monkeypatch: pytest.MonkeyPatch) -> None:
    lk = calendar_from_pack("LK", _fact("LK", holidays=_LK_HOLIDAYS), year=2027)
    assert lk.holidays_known_in(2027)
    assert not lk.holidays_known_in(2028)
    assert lk.holidays_known_in(2026)  # the package has 2026
    _patch_pack(monkeypatch, _fact("LK", holidays=_LK_HOLIDAYS))
    assert not calendar_for("LK", date(2028, 1, 1)).holidays_known
    # no calendar row: never known
    assert not calendar_from_pack("ZZ", None).holidays_known_in(2026)
    # a category the package cannot answer for and no pack dates: unknown for every year
    fact = PackCalendar(
        weekend=(Weekday.SAT, Weekday.SUN),
        holiday_source=HolidaySource.PYTHON_HOLIDAYS,
        holiday_country="US",
        holiday_categories=("no_such_category",),
        provenance=to_verify("https://example.test/gazette", what="synthetic"),
    )
    nope = calendar_from_pack("US", fact, year=2026)
    assert not nope.holidays_known
    assert not nope.holidays_known_in(2027)
    assert not calendar_from_pack("US", fact).holidays_known


class _Row:
    def __init__(self, day: date, kind: str) -> None:
        self.subdivision = None
        self.day = day
        self.kind = kind


def test_ac7_workspace_overrides_beat_pack_dates() -> None:
    base = calendar_from_pack(
        "LK",
        _fact("LK", holidays=_LK_HOLIDAYS, working=(date(2027, 1, 9),)),
        year=2027,
    )
    removed = apply_overrides(base, [_Row(date(2027, 1, 22), REMOVE)])
    assert removed.pack_holidays == base.pack_holidays
    assert removed.pack_working_days == base.pack_working_days
    assert removed.is_business_day(date(2027, 1, 22))
    assert removed.is_business_day(date(2027, 1, 9))
    added = apply_overrides(base, [_Row(date(2027, 1, 9), ADD)])
    assert not added.is_business_day(date(2027, 1, 9))
    # a removed pack holiday on a weekend stays non-business
    sat = calendar_from_pack(
        "LK", _fact("LK", holidays=(PackHoliday(date(2027, 1, 16), "Sat"),)), year=2027
    )
    assert not apply_overrides(sat, [_Row(date(2027, 1, 16), REMOVE)]).is_business_day(
        date(2027, 1, 16)
    )
