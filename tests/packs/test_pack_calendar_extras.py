from __future__ import annotations

from datetime import date

import pytest

from app.packs.facts import HolidaySource, PackCalendar, PackHoliday, Weekday, to_verify


def _fact(**extra: object) -> PackCalendar:
    return PackCalendar(
        weekend=(Weekday.SAT, Weekday.SUN),
        holiday_source=HolidaySource.PYTHON_HOLIDAYS,
        holiday_country="LK",
        provenance=to_verify("https://example.test/gazette", what="synthetic"),
        **extra,  # type: ignore[arg-type]
    )


def test_ac1_extras_validate() -> None:
    base = _fact()
    assert base.extra_holidays == ()
    assert base.extra_working_days == ()
    ok = _fact(
        extra_holidays=(PackHoliday(date(2027, 1, 22), "Duruthu Poya"),),
        extra_working_days=(date(2027, 1, 9),),
    )
    assert ok.extra_holidays[0].name == "Duruthu Poya"
    day = PackHoliday(date(2027, 1, 22), "A")
    with pytest.raises(ValueError, match="listed once"):
        _fact(extra_holidays=(day, PackHoliday(date(2027, 1, 22), "B")))
    with pytest.raises(ValueError, match="listed once"):
        _fact(extra_working_days=(date(2027, 1, 9), date(2027, 1, 9)))
    with pytest.raises(ValueError, match="either a holiday or a working day"):
        _fact(extra_holidays=(day,), extra_working_days=(date(2027, 1, 22),))
    with pytest.raises(ValueError, match="non-empty and trimmed"):
        PackHoliday(date(2027, 1, 22), "")
    with pytest.raises(ValueError, match="non-empty and trimmed"):
        PackHoliday(date(2027, 1, 22), " Poya")


def test_repr_shows_extras_only_when_set() -> None:
    assert "extra_" not in repr(_fact())
    shown = repr(_fact(extra_working_days=(date(2027, 1, 9),)))
    assert "extra_working_days=" in shown
    assert "extra_holidays" not in shown
