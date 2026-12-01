from __future__ import annotations

from app.clients.queue.factory import get_task_queue
from app.core import clock, tenancy
from app.db.session import SessionFactory, SessionMaker
from app.services.timer_dispatch_service import TimerDispatchService
from app.workers.base import SystemTask, TenantTask
from app.workers.celery_app import celery_app
from app.workers.runner import run_async


@celery_app.task(base=TenantTask, name="eximflow.ping")
def ping() -> str:
    """Smoke test: proves a task runs with its tenant context."""
    return str(tenancy.current().tenant_id)


def session_factory() -> SessionMaker:
    """Overridden in tests."""
    return SessionFactory


@celery_app.task(base=SystemTask, name="eximflow.timers.scan")
def scan_due_timers() -> int:
    """Beat: fan out one `fire_due` task per tenant with due timers (tenant ids only)."""
    service = TimerDispatchService(session_factory())
    return run_async(service.scan(get_task_queue(), now=clock.now()))


@celery_app.task(base=TenantTask, name="eximflow.timers.fire_due")
def fire_due_timers() -> int:
    """Claim and fire this tenant's due timers. Returns how many fired."""
    service = TimerDispatchService(session_factory())
    report = run_async(service.fire_due(tenancy.current(), now=clock.now()))
    return report.fired


# Task modules register themselves on import; Celery autodiscovers this module only.
# Registers the approval/outbox tasks and their beat schedule (autodiscovery imports this module).
from app.workers import approval_tasks  # noqa: E402, F401
from app.workers import documents as _documents  # noqa: E402, F401
