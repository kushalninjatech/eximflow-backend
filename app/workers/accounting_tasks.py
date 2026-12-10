"""Celery tasks that queue accounting pushes (ADR 0395): beat scans the workspaces every minute
and fans out one task each; a workspace's task turns its due pending sync items into
`accounting.push` outbox items (`app.services.accounting.sender`), which the outbox dispatcher
then sends."""

from __future__ import annotations

from app.clients.queue.factory import get_task_queue
from app.core import clock, tenancy
from app.db.session import SessionFactory
from app.services.accounting.sender import SEND_DUE_TASK, send_due, system_context, workspaces
from app.workers.base import SystemTask, TenantTask
from app.workers.celery_app import celery_app
from app.workers.runner import run_async

SEND_SCAN_TASK = "eximflow.accounting.send_scan"
SEND_SCAN_INTERVAL_S = 60.0

celery_app.conf.beat_schedule.update(
    {"accounting-send-scan": {"task": SEND_SCAN_TASK, "schedule": SEND_SCAN_INTERVAL_S}}
)


async def _fan_out() -> int:
    queue = get_task_queue()
    tenants = await workspaces(SessionFactory)
    for tenant_id in tenants:
        await queue.enqueue(SEND_DUE_TASK, system_context(tenant_id), {})
    return len(tenants)


@celery_app.task(base=SystemTask, name=SEND_SCAN_TASK)
def scan_accounting_sends() -> int:
    return run_async(_fan_out())


@celery_app.task(base=TenantTask, name=SEND_DUE_TASK)
def send_due_accounting() -> int:
    return run_async(send_due(SessionFactory, tenancy.current().tenant_id, now=clock.now()))
