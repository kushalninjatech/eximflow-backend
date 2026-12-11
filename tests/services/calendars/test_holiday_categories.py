"""#818: pack calendars choose the `holidays` package categories (ADR 0280)."""

from __future__ import annotations

from dataclasses import dataclass
from datetime import date

import holidays
import pytest

from app.packs.eu.vat import MEMBER_STATES
from app.packs.facts import FactStatus, HolidaySource, PackCalendar, Weekday, to_verify
from app.packs.registry import get_pack, list_packs
from app.services.calendars.business_days import calendar_for, calendar_from_pack
from app.services.calendars.workspace import ADD, REMOVE, apply_overrides

_WEEKEND = (Weekday.SAT, Weekday.SUN)


@dataclass(frozen=True)
class OverrideRow:
    subdivision: str | None
    day: date
    kind: str


def _fact(country: str | None, categories: tuple[str, ...] = ()) -> PackCalendar:
    return PackCalendar(
        weekend=_WEEKEND,
        holiday_source=HolidaySource.PYTHON_HOLIDAYS,
        holiday_country=country,
        holiday_categories=categories,
        provenance=to_verify("https://pypi.org/project/holidays/", "test", what="synthetic"),
    )


def _codes() -> list[str]:
    codes = {p.code for p in list_packs()} | set(MEMBER_STATES) | {"XI"}
    return sorted(codes - {"_global", "EU"})


def test_hk_good_friday_is_a_holiday() -> None:
    hk = calendar_for("HK", date(2026, 6, 1))
    assert hk.holiday_categories == ("optional",)
    assert not hk.is_business_day(date(2026, 4, 3))
    assert hk.holiday_name(date(2026, 4, 3)) == "Good Friday"
    assert not hk.is_business_day(date(2026, 4, 4))
    assert hk.holiday_name(date(2027, 3, 26)) == "Good Friday"
    assert hk.holiday_name(date(2027, 3, 27)) == "The day following Good Friday"
    assert not hk.is_business_day(date(2027, 3, 26))
    assert hk.add_business_days(date(2026, 4, 2), 1) == date(2026, 4, 8)
    assert hk.holiday_name(date(2026, 4, 5)) is None  # Sunday, `public` only
    assert calendar_for("SG", date(2026, 6, 1)).holiday_categories == ()


def test_packs_without_categories_keep_the_package_default() -> None:
    checked = 0
    for code in _codes():
        cal = calendar_for(code, date(2026, 12, 1))
        if not cal.calendar_known or cal.holiday_categories:
            continue
        assert cal.holiday_country is not None
        sub = cal.holiday_subdivision
        expected = set(holidays.country_holidays(cal.holiday_country, subdiv=sub, years=2026))
        # #978: plus the pack's own dates for 2026 (e.g. IN Id-ul-Zuha moved to 28 May)
        expected |= {d for d in cal.pack_holidays if d.year == 2026}
        got = {
            d
            for d in (
                date.fromordinal(n)
                for n in range(date(2026, 1, 1).toordinal(), date(2027, 1, 1).toordinal())
            )
            if cal.holiday_name(d) is not None
        }
        assert got == expected, code
        checked += 1
    assert checked >= 27


def test_every_named_category_is_supported() -> None:
    named = 0
    for code in _codes():
        cal = calendar_for(code, date(2026, 12, 1))
        if not cal.holiday_categories:
            continue
        named += 1
        holidays.country_holidays(
            cal.holiday_country or "",
            subdiv=cal.holiday_subdivision,
            years=2026,
            categories=cal.holiday_categories,
        )
        assert cal.holidays_known, code
    assert named >= 1


def test_unsupported_category_degrades() -> None:
    cal = calendar_from_pack("HK", _fact("HK", ("no_such_category",)))
    assert cal.calendar_known
    assert not cal.holidays_known
    assert cal.is_business_day(date(2026, 4, 3))  # unknown holidays: weekday stays a working day


def test_category_names_are_validated() -> None:
    with pytest.raises(ValueError, match="lower-case"):
        _fact("HK", ("Optional",))
    with pytest.raises(ValueError, match="once"):
        _fact("HK", ("optional", "optional"))
    assert _fact("HK", ("optional", "public")).holiday_categories == ("optional", "public")


def test_workspace_overrides_keep_the_category() -> None:
    base = calendar_for("HK", date(2026, 6, 1))
    good_friday = date(2026, 4, 3)
    kept = apply_overrides(base, [OverrideRow(subdivision=None, day=date(2026, 5, 4), kind=ADD)])
    assert kept.holiday_categories == ("optional",)
    assert not kept.is_business_day(good_friday)
    removed = apply_overrides(base, [OverrideRow(subdivision=None, day=good_friday, kind=REMOVE)])
    assert removed.is_business_day(good_friday)


def test_hk_calendar_names_optional() -> None:
    cal = get_pack("HK").calendar_on(date(2026, 12, 10))
    assert cal is not None
    assert cal.holiday_categories == ("optional",)
    assert any("Good Friday" in n for n in cal.notes)
    assert cal.provenance.status is FactStatus.TO_VERIFY
