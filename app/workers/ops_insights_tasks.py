"""Platform insights collector (#708, ADR 0703). Thin wrappers around `OpsInsightsService`: beat
fans out one task per active workspace each night for the UTC day that just ended; each computes
that workspace's snapshot in its own tenant transaction. Idempotent (the row is recomputed and
upserted). An operator's refresh enqueues the same task for today."""

from __future__ import annotations

from datetime import UTC, date

from celery.schedules import crontab

from app.clients.queue.factory import get_task_queue
from app.core import clock, tenancy
from app.services.ops_insights_service import (
    COLLECT_TASK,
    DAY,
    SCAN_TASK,
    OpsInsightsService,
)
from app.workers.base import SystemTask, TenantTask
from app.workers.celery_app import celery_app
from app.workers.runner import run_async
from app.workers.tasks import session_factory

celery_app.conf.beat_schedule.update(
    {"ops-insights-daily": {"task": SCAN_TASK, "schedule": crontab(minute=41, hour=2)}}
)


def _service() -> OpsInsightsService:
    return OpsInsightsService(session_factory())


@celery_app.task(base=SystemTask, name=SCAN_TASK)
def scan() -> int:
    yesterday = clock.now().astimezone(UTC).date() - DAY
    return run_async(_service().fan_out(get_task_queue(), yesterday))


@celery_app.task(base=TenantTask, name=COLLECT_TASK)
def collect_tenant(day: str) -> bool:
    return run_async(_service().collect_tenant(tenancy.current(), date.fromisoformat(day)))
