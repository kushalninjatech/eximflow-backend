"""Report schedule runs (#281), the pure parts: missed slots are skipped, the file name's date
is the cadence's local date, and arming dedupes per slot. No database."""

from __future__ import annotations

import uuid
from datetime import UTC, datetime
from typing import Any

import pytest

from app.models.report_schedule import ReportSchedule
from app.services.report_schedule_cadence import parse_cadence
from app.services.report_schedule_runner import (
    TIMER_KIND,
    arm_schedule,
    file_name,
    next_slot,
)

DAILY_KOLKATA = {"frequency": "daily", "time": "09:00", "timezone": "Asia/Kolkata"}


def test_next_slot_skips_missed() -> None:
    cadence = parse_cadence(DAILY_KOLKATA)
    slot = datetime(2026, 12, 5, 3, 30, tzinfo=UTC)
    # On time: the next day's slot.
    assert next_slot(cadence, slot, slot) == datetime(2026, 12, 6, 3, 30, tzinfo=UTC)
    # Worker down three days: the 12-05 slot fires on 12-08 05:00Z; 12-06..12-08 are skipped.
    late = datetime(2026, 12, 8, 5, 0, tzinfo=UTC)
    assert next_slot(cadence, slot, late) == datetime(2026, 12, 9, 3, 30, tzinfo=UTC)


def test_file_name_uses_cadence_timezone() -> None:
    kolkata = parse_cadence(DAILY_KOLKATA)
    utc = parse_cadence({**DAILY_KOLKATA, "timezone": "UTC"})
    # 20:00Z on 12-02 is already 12-03 in Kolkata.
    at = datetime(2026, 12, 2, 20, 0, tzinfo=UTC)
    assert file_name("receivables-ageing", ".xlsx", kolkata, at) == (
        "receivables-ageing-2026-12-03.xlsx"
    )
    assert file_name("order_book", ".csv", utc, at) == "order-book-2026-12-02.csv"


class FakeTimers:
    def __init__(self) -> None:
        self.cancelled: list[tuple[str, uuid.UUID]] = []
        self.scheduled: list[dict[str, Any]] = []

    async def cancel_for_subject(self, subject_type: str, subject_id: uuid.UUID) -> int:
        self.cancelled.append((subject_type, subject_id))
        return 1

    async def schedule(self, **kw: Any) -> object:
        self.scheduled.append(kw)
        return object()


def _schedule(next_run_at: datetime | None) -> ReportSchedule:
    return ReportSchedule(
        id=uuid.uuid4(), tenant_id=uuid.uuid4(), cadence=DAILY_KOLKATA, next_run_at=next_run_at
    )


@pytest.mark.asyncio
async def test_arm_schedule_dedupe_key() -> None:
    slot = datetime(2026, 12, 4, 3, 30, tzinfo=UTC)
    schedule = _schedule(slot)
    timers = FakeTimers()
    await arm_schedule(timers, schedule, cancel_others=True)
    assert timers.cancelled == [("report_schedule", schedule.id)]
    [armed] = timers.scheduled
    assert armed == {
        "tenant_id": schedule.tenant_id,
        "kind": TIMER_KIND,
        "subject_type": "report_schedule",
        "subject_id": schedule.id,
        "due_at": slot,
        "payload": {"schedule_id": str(schedule.id), "scheduled_for": slot.isoformat()},
        "dedupe_key": f"report_schedule.run:{schedule.id}:{slot.isoformat()}",
        "rearm": True,
    }
    # The handler never cancels the timer that is firing.
    handler = FakeTimers()
    await arm_schedule(handler, schedule, cancel_others=False)
    assert handler.cancelled == []
    assert len(handler.scheduled) == 1
    # No next run (paused, archived, pending approval): cancelled, nothing armed.
    idle = FakeTimers()
    await arm_schedule(idle, _schedule(None), cancel_others=True)
    assert len(idle.cancelled) == 1
    assert idle.scheduled == []
