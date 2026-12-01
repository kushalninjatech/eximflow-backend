"""Quiet hours, backoff and recipient time zones (pure)."""

from __future__ import annotations

from datetime import UTC, datetime, time, timedelta
from zoneinfo import ZoneInfo

import pytest
from hypothesis import given
from hypothesis import strategies as st

from app.core.delivery import (
    COUNTRY_TIME_ZONES,
    backoff_delay,
    quiet_hours_end,
    recipient_time_zone,
)
from app.core.edit_diff import edit_diff, word_ops
from app.core.ids import new_id, uuid7_time

START, END = time(20), time(8)


def test_recipient_time_zone() -> None:
    assert recipient_time_zone("DE", "Asia/Kolkata") == "Europe/Berlin"
    assert recipient_time_zone("de", "UTC") == "Europe/Berlin"
    assert recipient_time_zone("ZZ", "Asia/Kolkata") == "Asia/Kolkata"
    assert recipient_time_zone(None, "Not/AZone") == "UTC"
    for zone in COUNTRY_TIME_ZONES.values():
        ZoneInfo(zone)


@pytest.mark.parametrize(
    ("utc", "expected"),
    [
        # Berlin is UTC+1 in December.
        (datetime(2026, 12, 1, 10, 0, tzinfo=UTC), None),  # 11:00 local
        (datetime(2026, 12, 1, 19, 30, tzinfo=UTC), datetime(2026, 12, 2, 7, 0, tzinfo=UTC)),
        (datetime(2026, 12, 2, 2, 0, tzinfo=UTC), datetime(2026, 12, 2, 7, 0, tzinfo=UTC)),
        (datetime(2026, 12, 1, 6, 59, tzinfo=UTC), datetime(2026, 12, 1, 7, 0, tzinfo=UTC)),
        (datetime(2026, 12, 1, 7, 0, tzinfo=UTC), None),  # exactly 08:00 local
        (datetime(2026, 12, 1, 18, 59, tzinfo=UTC), None),  # 19:59 local
    ],
)
def test_quiet_hours_in_recipient_zone(utc: datetime, expected: datetime | None) -> None:
    assert quiet_hours_end(utc, "Europe/Berlin", START, END) == expected


def test_quiet_window_within_a_day() -> None:
    at = datetime(2026, 12, 1, 13, 0, tzinfo=UTC)
    assert quiet_hours_end(at, "UTC", time(12), time(14)) == datetime(
        2026, 12, 1, 14, 0, tzinfo=UTC
    )
    assert quiet_hours_end(at, "UTC", time(9), time(9)) is None


def test_quiet_hours_need_aware_times_and_survive_bad_zones() -> None:
    with pytest.raises(ValueError, match="aware"):
        quiet_hours_end(datetime(2026, 12, 1, 22, 0), "UTC", START, END)  # noqa: DTZ001
    assert quiet_hours_end(datetime(2026, 12, 1, 22, 0, tzinfo=UTC), "Bad/Zone", START, END)


def test_quiet_hours_end_over_a_dst_change() -> None:
    # New York switches to EDT on 2027-03-14 at 02:00; 08:00 local is then 12:00 UTC.
    at = datetime(2027, 3, 14, 3, 0, tzinfo=UTC)  # 22:00 EST on the 13th
    assert quiet_hours_end(at, "America/New_York", START, END) == datetime(
        2027, 3, 14, 12, 0, tzinfo=UTC
    )


@given(
    st.datetimes(
        min_value=datetime(2026, 1, 1),  # noqa: DTZ001
        max_value=datetime(2028, 12, 31),  # noqa: DTZ001
        timezones=st.just(UTC),
    ),
    st.sampled_from(
        ["UTC", "Europe/Berlin", "Asia/Kolkata", "America/New_York", "Pacific/Auckland"]
    ),
)
def test_property_quiet_hours_resume_is_later_and_outside_quiet_hours(
    now: datetime, zone: str
) -> None:
    resume = quiet_hours_end(now, zone, START, END)
    if resume is None:
        return
    assert resume > now
    assert resume - now <= timedelta(hours=13)
    assert quiet_hours_end(resume, zone, START, END) is None


def test_backoff_grows_and_is_capped() -> None:
    def low() -> float:
        return 0.0

    def high() -> float:
        return 0.999999

    assert backoff_delay(1, base_s=30, cap_s=3600, rand=low) == timedelta(seconds=15)
    assert backoff_delay(2, base_s=30, cap_s=3600, rand=low) == timedelta(seconds=30)
    assert backoff_delay(10, base_s=30, cap_s=3600, rand=low) == timedelta(seconds=1800)
    assert backoff_delay(10, base_s=30, cap_s=3600, rand=high) < timedelta(seconds=3600)
    with pytest.raises(ValueError, match="from 1"):
        backoff_delay(0, base_s=30, cap_s=60, rand=low)


@given(st.integers(min_value=1, max_value=200), st.floats(min_value=0, max_value=0.999999))
def test_property_backoff_bounds(attempt: int, r: float) -> None:
    delay = backoff_delay(attempt, base_s=30, cap_s=3600, rand=lambda: r).total_seconds()
    step = min(3600, 30 * 2 ** (attempt - 1))
    assert step / 2 <= delay < step or delay == step / 2


def test_edit_diff_is_structured() -> None:
    diff = edit_diff(
        {"subject": "SI", "body": "Send by Friday.", "attachments": []},
        {"subject": "SI", "body": "Send by Monday.", "attachments": ["a"]},
    )
    assert set(diff) == {"body", "attachments"}
    assert diff["body"]["ops"] == [{"op": "replace", "from": "Friday.", "to": "Monday."}]
    assert "ops" not in diff["attachments"]
    assert edit_diff({"a": 1}, {"a": 1}) == {}
    assert word_ops("a b", "a b c") == [{"op": "insert", "from": "", "to": " c"}]


def test_uuid7_time() -> None:
    value = new_id()
    stamp = uuid7_time(value)
    assert stamp is not None
    assert abs((stamp - datetime.now(UTC)).total_seconds()) < 60  # noqa: TID251
    assert uuid7_time(__import__("uuid").uuid4()) is None
