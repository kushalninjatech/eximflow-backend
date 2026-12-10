"""The weekly operator digest task is registered and scheduled Monday 03:30 UTC (#712)."""

from __future__ import annotations

from app.workers import tasks  # noqa: F401  (registers every task module)
from app.workers.celery_app import celery_app


def test_digest_task_and_beat_entry() -> None:
    entry = celery_app.conf.beat_schedule["ops-weekly-digest"]
    assert entry["task"] == "eximflow.ops_digest.weekly"
    schedule = entry["schedule"]
    assert (schedule.minute, schedule.hour, schedule.day_of_week) == ({30}, {3}, {1})
    assert "eximflow.ops_digest.weekly" in celery_app.tasks
