"""Slot math of the "done for you" digest (#589, ADR 0459 part 2c): pure functions."""

from __future__ import annotations

from datetime import UTC, datetime
from zoneinfo import ZoneInfo

from app.services.autonomy_digest import next_slot, previous_slot

KOLKATA = ZoneInfo("Asia/Kolkata")
BERLIN = ZoneInfo("Europe/Berlin")


def utc(*args: int) -> datetime:
    return datetime(*args, tzinfo=UTC)


def local(zone: ZoneInfo, *args: int) -> datetime:
    return datetime(*args, tzinfo=zone).astimezone(UTC)


def test_ac4_slots_daily_twice_weekly_and_dst() -> None:
    # daily: the next 18:00 local (2026-12-01 is a Tuesday)
    assert next_slot(utc(2026, 12, 1, 4, 30), "daily", KOLKATA) == utc(2026, 12, 1, 12, 30)
    assert next_slot(utc(2026, 12, 1, 13, 0), "daily", KOLKATA) == utc(2026, 12, 2, 12, 30)
    # a time exactly on a slot moves to the following one
    assert next_slot(utc(2026, 12, 1, 12, 30), "daily", KOLKATA) == utc(2026, 12, 2, 12, 30)
    assert previous_slot(utc(2026, 12, 1, 12, 30), "daily", KOLKATA) == utc(2026, 11, 30, 12, 30)

    # twice a day: 12:00 then 18:00 local
    assert next_slot(utc(2026, 12, 1, 4, 30), "twice_daily", KOLKATA) == utc(2026, 12, 1, 6, 30)
    assert next_slot(utc(2026, 12, 1, 6, 30), "twice_daily", KOLKATA) == utc(2026, 12, 1, 12, 30)
    assert next_slot(utc(2026, 12, 1, 12, 30), "twice_daily", KOLKATA) == utc(2026, 12, 2, 6, 30)
    assert previous_slot(utc(2026, 12, 1, 6, 30), "twice_daily", KOLKATA) == utc(
        2026, 11, 30, 12, 30
    )
    assert previous_slot(utc(2026, 12, 1, 12, 30), "twice_daily", KOLKATA) == utc(
        2026, 12, 1, 6, 30
    )

    # weekly: Friday 18:00 local (2026-12-04 is a Friday)
    assert next_slot(utc(2026, 12, 1, 4, 30), "weekly", KOLKATA) == utc(2026, 12, 4, 12, 30)
    assert next_slot(utc(2026, 12, 4, 12, 30), "weekly", KOLKATA) == utc(2026, 12, 11, 12, 30)
    assert previous_slot(utc(2026, 12, 4, 12, 30), "weekly", KOLKATA) == utc(2026, 11, 27, 12, 30)

    # DST (Europe/Berlin): last Sunday of March (29th) and October (25th), 2026.
    # Friday 27 Mar is CET (+1), Monday 30 Mar is CEST (+2): 18:00 local stays 18:00 local.
    assert next_slot(utc(2026, 3, 28, 12, 0), "daily", BERLIN) == utc(2026, 3, 28, 17, 0)
    assert next_slot(utc(2026, 3, 28, 17, 0), "daily", BERLIN) == utc(2026, 3, 29, 16, 0)
    assert next_slot(utc(2026, 3, 29, 16, 0), "daily", BERLIN) == utc(2026, 3, 30, 16, 0)
    assert previous_slot(utc(2026, 3, 29, 16, 0), "daily", BERLIN) == utc(2026, 3, 28, 17, 0)
    assert next_slot(utc(2026, 3, 23, 0, 0), "weekly", BERLIN) == local(BERLIN, 2026, 3, 27, 18)
    assert next_slot(utc(2026, 3, 27, 17, 0), "weekly", BERLIN) == local(BERLIN, 2026, 4, 3, 18)
    assert previous_slot(local(BERLIN, 2026, 4, 3, 18), "weekly", BERLIN) == utc(2026, 3, 27, 17, 0)
    assert next_slot(utc(2026, 10, 24, 12, 0), "twice_daily", BERLIN) == utc(2026, 10, 24, 16, 0)
    assert next_slot(utc(2026, 10, 24, 16, 0), "twice_daily", BERLIN) == utc(2026, 10, 25, 11, 0)
    assert next_slot(utc(2026, 10, 25, 11, 0), "twice_daily", BERLIN) == utc(2026, 10, 25, 17, 0)
    assert previous_slot(utc(2026, 10, 25, 17, 0), "twice_daily", BERLIN) == utc(
        2026, 10, 25, 11, 0
    )
    assert previous_slot(utc(2026, 10, 25, 11, 0), "twice_daily", BERLIN) == utc(
        2026, 10, 24, 16, 0
    )


def test_ac4_previous_slot_inverts_next_slot() -> None:
    for zone in (KOLKATA, BERLIN, ZoneInfo("UTC"), ZoneInfo("America/New_York")):
        for schedule in ("daily", "twice_daily", "weekly"):
            moment = utc(2026, 3, 25, 3, 17)
            for _ in range(20):
                slot = next_slot(moment, schedule, zone)
                assert slot > moment
                assert next_slot(previous_slot(slot, schedule, zone), schedule, zone) == slot
                moment = slot
