"""AI usage rollup (ADR 0214). Thin wrappers around `AIUsageRollup`: beat fans out one task per
active tenant each night; each reconciles this month and last month from their events and adds
the internal model cost from `ai_runs`. Idempotent (totals are recomputed, never added)."""

from __future__ import annotations

from celery.schedules import crontab

from app.clients.queue.factory import get_task_queue
from app.core import clock, tenancy
from app.services.ai_usage_service import ROLLUP_TENANT_TASK, AIUsageRollup
from app.workers.base import SystemTask, TenantTask
from app.workers.celery_app import celery_app
from app.workers.runner import run_async
from app.workers.tasks import session_factory

ROLLUP_SCAN_TASK = "eximflow.ai_usage.rollup_scan"

celery_app.conf.beat_schedule.update(
    {
        # Nightly, after the partitions task: last month closes in every time zone by then.
        "ai-usage-rollup": {"task": ROLLUP_SCAN_TASK, "schedule": crontab(minute=23, hour=3)},
    }
)


def _rollup() -> AIUsageRollup:
    return AIUsageRollup(session_factory())


@celery_app.task(base=SystemTask, name=ROLLUP_SCAN_TASK)
def rollup_scan() -> int:
    return run_async(_rollup().fan_out(get_task_queue()))


@celery_app.task(base=TenantTask, name=ROLLUP_TENANT_TASK)
def rollup_tenant() -> int:
    report = run_async(_rollup().rollup_tenant(tenancy.current(), now=clock.now()))
    return report.rows
