"""`next_run_at` for report schedules (RPT-15, #264 AC1 and AC4): pure, across month ends, leap
years and daylight-saving changes."""

from __future__ import annotations

from datetime import UTC, datetime
from typing import Any

import pytest

from app.services.report_schedule_cadence import (
    CadenceError,
    ScheduleFrequency,
    next_run,
    parse_cadence,
    valid_timezone,
)


def cadence(**kw: Any) -> dict[str, Any]:
    return {"frequency": "daily", "time": "09:00", "timezone": "UTC", **kw}


def at(*args: int) -> datetime:
    return datetime(*args, tzinfo=UTC)  # type: ignore[misc]


# ---------------------------------------------------------------- AC1


def test_ac1_weekly_monday_and_thursday_in_kolkata() -> None:
    c = parse_cadence(
        cadence(frequency="weekly", weekdays=[4, 1, 1], time="09:00", timezone="Asia/Kolkata")
    )
    assert c.weekdays == (1, 4)
    # Wednesday 2026-12-09 10:00Z -> Thursday 2026-12-10 09:00 IST = 03:30Z.
    assert next_run(c, at(2026, 12, 9, 10, 0)) == at(2026, 12, 10, 3, 30)
    # Thursday at 03:30Z exactly is not "after": the next run is Monday 2026-12-14.
    assert next_run(c, at(2026, 12, 10, 3, 30)) == at(2026, 12, 14, 3, 30)
    # Late Sunday UTC is already Monday morning in Kolkata, before 09:00: that Monday.
    assert next_run(c, at(2026, 12, 13, 20, 0)) == at(2026, 12, 14, 3, 30)
    assert c.as_json() == {
        "frequency": "weekly",
        "weekdays": [1, 4],
        "day_of_month": None,
        "time": "09:00",
        "timezone": "Asia/Kolkata",
    }


def test_daily_runs_today_or_tomorrow() -> None:
    c = parse_cadence(cadence(time="18:15"))
    assert next_run(c, at(2026, 12, 10, 8, 0)) == at(2026, 12, 10, 18, 15)
    assert next_run(c, at(2026, 12, 10, 18, 15)) == at(2026, 12, 11, 18, 15)
    # Daily ignores an empty weekday list sent by a form.
    assert parse_cadence(cadence(weekdays=[], day_of_month=None)).weekdays == ()


# ---------------------------------------------------------------- AC4


def test_ac4_last_day_of_february_in_leap_and_common_years() -> None:
    c = parse_cadence(cadence(frequency="monthly", day_of_month=-1, time="07:00"))
    assert next_run(c, at(2027, 2, 1)) == at(2027, 2, 28, 7, 0)
    assert next_run(c, at(2028, 2, 1)) == at(2028, 2, 29, 7, 0)
    # After February's run: the last day of March.
    assert next_run(c, at(2028, 2, 29, 7, 0)) == at(2028, 3, 31, 7, 0)
    assert next_run(c, at(2026, 4, 30, 6, 59)) == at(2026, 4, 30, 7, 0)


def test_ac4_monthly_on_a_fixed_day() -> None:
    c = parse_cadence(cadence(frequency="monthly", day_of_month=28, time="23:30"))
    assert next_run(c, at(2027, 2, 28, 23, 30)) == at(2027, 3, 28, 23, 30)
    assert next_run(c, at(2027, 2, 3)) == at(2027, 2, 28, 23, 30)


@pytest.mark.parametrize("day", [31, 29, 0, -2, "1", 1.0, None])
def test_ac4_day_of_month_out_of_range_is_refused(day: object) -> None:
    with pytest.raises(CadenceError) as refused:
        parse_cadence(cadence(frequency="monthly", day_of_month=day))
    assert refused.value.field == "day_of_month"


def test_ac4_london_keeps_its_wall_time_across_dst() -> None:
    c = parse_cadence(cadence(time="09:00", timezone="Europe/London"))
    # GMT in winter, BST from 2027-03-28.
    assert next_run(c, at(2027, 3, 27, 10, 0)) == at(2027, 3, 28, 8, 0)
    assert next_run(c, at(2027, 3, 26, 10, 0)) == at(2027, 3, 27, 9, 0)
    # Back to GMT on 2027-10-31.
    assert next_run(c, at(2027, 10, 30, 9, 0)) == at(2027, 10, 31, 9, 0)
    assert next_run(c, at(2027, 10, 29, 9, 0)) == at(2027, 10, 30, 8, 0)


def test_ac4_london_skipped_and_repeated_hours() -> None:
    # 01:30 does not exist on 2027-03-28 (01:00 GMT -> 02:00 BST): it runs at 02:30 BST.
    skipped = parse_cadence(cadence(time="01:30", timezone="Europe/London"))
    assert next_run(skipped, at(2027, 3, 27, 12, 0)) == at(2027, 3, 28, 1, 30)
    # 01:30 happens twice on 2027-10-31: the first time (BST, 00:30Z), and only once.
    repeated = parse_cadence(cadence(time="01:30", timezone="Europe/London"))
    first = next_run(repeated, at(2027, 10, 30, 12, 0))
    assert first == at(2027, 10, 31, 0, 30)
    assert next_run(repeated, first) == at(2027, 11, 1, 1, 30)


# ---------------------------------------------------------------- validation


@pytest.mark.parametrize(
    ("raw", "field"),
    [
        (cadence(frequency="hourly"), "frequency"),
        (cadence(time="9:00"), "time"),
        (cadence(time="24:00"), "time"),
        (cadence(time="09:60"), "time"),
        (cadence(timezone="Mars/Olympus"), "timezone"),
        (cadence(timezone="../etc/passwd"), "timezone"),
        (cadence(timezone=None), "timezone"),
        (cadence(frequency="weekly"), "weekdays"),
        (cadence(frequency="weekly", weekdays=[]), "weekdays"),
        (cadence(frequency="weekly", weekdays=[0]), "weekdays"),
        (cadence(frequency="weekly", weekdays=[8]), "weekdays"),
        (cadence(frequency="weekly", weekdays=[True]), "weekdays"),
        (cadence(weekdays=[1]), "weekdays"),
        (cadence(day_of_month=3), "day_of_month"),
        (cadence(frequency="weekly", weekdays=[1], day_of_month=3), "day_of_month"),
    ],
)
def test_invalid_cadences_name_the_field(raw: dict[str, Any], field: str) -> None:
    with pytest.raises(CadenceError) as refused:
        parse_cadence(raw)
    assert refused.value.field == field
    assert refused.value.message


def test_timezones() -> None:
    assert valid_timezone("Asia/Kolkata")
    assert valid_timezone("UTC")
    assert not valid_timezone("")
    assert not valid_timezone("Nowhere/Town")
    assert parse_cadence(cadence()).frequency is ScheduleFrequency.DAILY


def test_naive_after_is_refused() -> None:
    with pytest.raises(ValueError, match="aware"):
        next_run(parse_cadence(cadence()), datetime(2027, 1, 1))  # noqa: DTZ001
