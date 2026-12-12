"""Weekly operator digest (#712). Beat enqueues it Monday 03:30 UTC (after the 02:41 snapshots);
it emails every active platform operator once per ISO week through the platform outbox."""

from __future__ import annotations

from datetime import UTC

from celery.schedules import crontab

from app.core import clock
from app.core.config import get_settings
from app.services.operator_mail_service import OperatorMailService
from app.workers.base import SystemTask
from app.workers.celery_app import celery_app
from app.workers.runner import run_async
from app.workers.tasks import session_factory

DIGEST_TASK = "eximflow.ops_digest.weekly"

celery_app.conf.beat_schedule.update(
    {
        "ops-weekly-digest": {
            "task": DIGEST_TASK,
            "schedule": crontab(minute=30, hour=3, day_of_week=1),
        }
    }
)


@celery_app.task(base=SystemTask, name=DIGEST_TASK)
def weekly_digest() -> int:
    today = clock.now().astimezone(UTC).date()
    return run_async(
        OperatorMailService(session_factory(), get_settings()).send_weekly_digest(today=today)
    )
