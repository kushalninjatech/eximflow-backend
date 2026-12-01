"""Celery tasks for tracking's polling fallback (ADR 0055). Thin wrappers around
`TrackingSyncService`: beat fans out one task per tenant with due subscriptions; each tenant task
registers, polls or stops its subscriptions at the provider."""

from __future__ import annotations

from app.clients.queue.factory import get_task_queue
from app.clients.tracking.factory import get_tracking_providers
from app.core import tenancy
from app.core.config import get_settings
from app.db.session import SessionFactory
from app.services.tracking_sync_service import POLL_TENANT_TASK, TrackingSyncService
from app.services.tracking_wiring import build_tracking_service, tracking_settings
from app.workers.base import SystemTask, TenantTask
from app.workers.celery_app import celery_app
from app.workers.runner import run_async

POLL_SCAN_TASK = "eximflow.tracking.poll_scan"

celery_app.conf.beat_schedule.update(
    {
        "tracking-poll-scan": {
            "task": POLL_SCAN_TASK,
            "schedule": get_settings().tracking_poll_scan_s,
        }
    }
)


def sync_service() -> TrackingSyncService:
    settings = get_settings()
    providers = get_tracking_providers()
    return TrackingSyncService(
        SessionFactory,
        providers,
        settings=tracking_settings(settings),
        build=lambda ctx, unit: build_tracking_service(
            ctx, unit, providers=providers, settings=settings
        ),
    )


@celery_app.task(base=SystemTask, name=POLL_SCAN_TASK)
def scan_tracking_polls() -> int:
    settings = get_settings()
    return run_async(
        sync_service().fan_out(get_task_queue(), max_tenants=settings.tracking_max_tenants_per_scan)
    )


@celery_app.task(base=TenantTask, name=POLL_TENANT_TASK)
def poll_tenant() -> int:
    report = run_async(sync_service().poll_tenant(tenancy.current()))
    return report.fetched + report.registered + report.stopped
