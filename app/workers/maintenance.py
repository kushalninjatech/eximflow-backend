"""Housekeeping beat tasks (ADR 0042). Thin wrappers around `app.services.maintenance_service`."""

from __future__ import annotations

from datetime import timedelta

from celery.schedules import crontab

from app.clients.queue.factory import get_task_queue
from app.core import clock, tenancy
from app.core.config import get_settings
from app.services.maintenance_service import (
    TENANT_SWEEP_TASK,
    MaintenanceService,
    MaintenanceSettings,
)
from app.workers.base import SystemTask, TenantTask
from app.workers.celery_app import celery_app
from app.workers.runner import run_async
from app.workers.tasks import session_factory

PARTITIONS_TASK = "eximflow.maintenance.partitions"
PURGE_TASK = "eximflow.maintenance.purge"
SWEEP_SCAN_TASK = "eximflow.maintenance.sweep_scan"

celery_app.conf.beat_schedule.update(
    {
        # Daily: next months' partitions of every partitioned table, well before they're needed.
        "maintenance-partitions": {
            "task": PARTITIONS_TASK,
            "schedule": crontab(minute=17, hour=2),
        },
        # Hourly: expired idempotency keys, webhook replay rows past the retention window.
        "maintenance-purge": {"task": PURGE_TASK, "schedule": crontab(minute=41)},
        # Every 15 minutes: per tenant, risk refresh sweep and stuck document renders.
        "maintenance-sweep": {"task": SWEEP_SCAN_TASK, "schedule": 900.0},
    }
)


def _service() -> MaintenanceService:
    settings = get_settings()
    return MaintenanceService(
        session_factory(),
        MaintenanceSettings(
            api_key_log_retention=timedelta(days=settings.api_key_log_retention_days),
            webhook_delivery_retention=timedelta(days=settings.webhook_delivery_retention_days),
        ),
    )


@celery_app.task(base=SystemTask, name=PARTITIONS_TASK)
def ensure_partitions() -> int:
    return sum(run_async(_service().ensure_partitions(now=clock.now())).values())


@celery_app.task(base=SystemTask, name=PURGE_TASK)
def purge() -> int:
    report = run_async(_service().purge(now=clock.now()))
    return report.idempotency_keys + report.webhook_events


@celery_app.task(base=SystemTask, name=SWEEP_SCAN_TASK)
def sweep_scan() -> int:
    return run_async(_service().fan_out(get_task_queue()))


@celery_app.task(base=TenantTask, name=TENANT_SWEEP_TASK)
def sweep_tenant() -> int:
    report = run_async(
        _service().sweep_tenant(tenancy.current(), get_task_queue(), now=clock.now())
    )
    return report.risk_changed + report.documents_requeued
