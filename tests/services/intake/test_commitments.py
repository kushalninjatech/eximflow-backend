"""Promise due times, parsed deterministically in the sender's zone (frozen inputs)."""

from __future__ import annotations

from datetime import UTC, datetime, timedelta
from zoneinfo import ZoneInfo

import pytest

from app.services.intake.commitments import (
    CHECK_GRACE,
    from_reader,
    parse_due,
    resolve_due,
    zone,
)

BERLIN = "Europe/Berlin"
KOLKATA = "Asia/Kolkata"
# Monday 30 Nov 2026, 09:15 UTC = 10:15 Berlin = 14:45 Kolkata.
SENT = datetime(2026, 11, 30, 9, 15, tzinfo=UTC)


def local(tz: str, *args: int) -> datetime:
    return datetime(*args, tzinfo=ZoneInfo(tz))  # type: ignore[misc]


@pytest.mark.parametrize(
    ("text", "tz", "expected"),
    [
        ("will send by 6 pm", BERLIN, (2026, 11, 30, 18, 0)),
        ("by 6pm today", BERLIN, (2026, 11, 30, 18, 0)),
        ("by 18:00", BERLIN, (2026, 11, 30, 18, 0)),
        ("by 5.30 p.m.", BERLIN, (2026, 11, 30, 17, 30)),
        ("tomorrow by 11 am", BERLIN, (2026, 12, 1, 11, 0)),
        ("by tomorrow", BERLIN, (2026, 12, 1, 18, 0)),
        ("by EOD", BERLIN, (2026, 11, 30, 18, 0)),
        ("by end of day tomorrow", BERLIN, (2026, 12, 1, 18, 0)),
        ("by noon", BERLIN, (2026, 11, 30, 12, 0)),
        ("by Wednesday", BERLIN, (2026, 12, 2, 18, 0)),
        ("by Monday 10 am", BERLIN, (2026, 12, 7, 10, 0)),
        ("aaj shaam 6 baje tak bhej denge", KOLKATA, (2026, 11, 30, 18, 0)),
        ("kal subah bhej denge", KOLKATA, (2026, 12, 1, 10, 0)),
        ("parso tak", KOLKATA, (2026, 12, 2, 18, 0)),
        ("day after tomorrow", BERLIN, (2026, 12, 2, 18, 0)),
    ],
)
def test_parse_due(text: str, tz: str, expected: tuple[int, ...]) -> None:
    due = parse_due(text, SENT, tz)
    assert due is not None
    assert due.due_at == local(tz, *expected)
    assert due.check_at == due.due_at + CHECK_GRACE
    assert due.source == "text"


def test_in_hours_counts_from_the_sent_time() -> None:
    due = parse_due("will revert within 2 hours", SENT, BERLIN)
    assert due is not None
    assert due.due_at == SENT + timedelta(hours=2)


def test_a_time_already_past_today_means_tomorrow() -> None:
    late = datetime(2026, 11, 30, 19, 0, tzinfo=UTC)  # 20:00 Berlin
    due = parse_due("by 6 pm", late, BERLIN)
    assert due is not None
    assert due.due_at == local(BERLIN, 2026, 12, 1, 18, 0)


def test_no_time_expression_is_none() -> None:
    assert parse_due("we will send it soon", SENT, BERLIN) is None


def test_check_is_fifteen_minutes_after() -> None:
    due = parse_due("by 6 pm", SENT, BERLIN)
    assert due is not None
    assert due.check_at.astimezone(ZoneInfo(BERLIN)).strftime("%H:%M") == "18:15"


def test_reader_suggestion_used_only_when_text_has_no_time() -> None:
    found = resolve_due(["soon"], "2026-11-30T16:00", SENT, BERLIN)
    assert found is not None
    assert found.source == "reader"
    assert found.due_at == local(BERLIN, 2026, 11, 30, 16, 0)
    text_first = resolve_due(["by 6 pm"], "2026-11-30T16:00", SENT, BERLIN)
    assert text_first is not None
    assert text_first.source == "text"


@pytest.mark.parametrize(
    "value",
    [None, "", "not a date", "2026-11-29T10:00", "2027-06-01T10:00", "2026-11-30T09:00"],
)
def test_implausible_reader_times_are_dropped(value: str | None) -> None:
    assert from_reader(value, SENT, BERLIN) is None


def test_past_text_times_fall_back_to_the_reader() -> None:
    late = datetime(2026, 11, 30, 19, 0, tzinfo=UTC)
    assert resolve_due(["by 6 pm today"], None, late, BERLIN) is None


def test_unknown_zone_is_utc() -> None:
    assert zone("Mars/Olympus") == ZoneInfo("UTC")
    assert zone(None) == ZoneInfo("UTC")
