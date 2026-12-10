"""AI credits monthly cycle (ticket #707, ADR 0702). Thin wrappers around `EarlyAccessCycle`: beat
fans out one task per active workspace every hour (a month starts at local midnight in each time
zone); each puts the workspace on the Early access plan if it has none and posts the month's
grant once. Idempotent (source keys), so the first run is also the backfill."""

from __future__ import annotations

from celery.schedules import crontab

from app.clients.queue.factory import get_task_queue
from app.core import clock, tenancy
from app.services.early_access_service import CYCLE_SCAN_TASK, CYCLE_TENANT_TASK, EarlyAccessCycle
from app.workers.base import SystemTask, TenantTask
from app.workers.celery_app import celery_app
from app.workers.runner import run_async
from app.workers.tasks import session_factory

celery_app.conf.beat_schedule.update(
    {
        "ai-credits-cycle": {"task": CYCLE_SCAN_TASK, "schedule": crontab(minute=7)},
    }
)


def _cycle() -> EarlyAccessCycle:
    return EarlyAccessCycle(session_factory())


@celery_app.task(base=SystemTask, name=CYCLE_SCAN_TASK)
def cycle_scan() -> int:
    return run_async(_cycle().fan_out(get_task_queue()))


@celery_app.task(base=TenantTask, name=CYCLE_TENANT_TASK)
def cycle_tenant() -> str:
    result = run_async(_cycle().cycle_tenant(tenancy.current().tenant_id, now=clock.now()))
    return result.skipped or str(result.granted)
