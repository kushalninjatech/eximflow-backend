"""Celery tasks for the outbox dispatcher and approval expiry (ADR 0027). Thin wrappers around
`app.services.approval_jobs`.

Beat runs the two scans; each fans out one task per tenant with due work.
"""

from __future__ import annotations

from app.clients.messaging.factory import get_action_senders, get_messaging_sender
from app.clients.queue.factory import get_task_queue
from app.clients.ratelimit.factory import get_rate_limiter
from app.core import tenancy
from app.core.config import get_settings
from app.db.session import SessionFactory
from app.services import approval_jobs
from app.workers.base import SystemTask, TenantTask
from app.workers.celery_app import celery_app
from app.workers.runner import run_async

OUTBOX_SCAN_TASK = "eximflow.outbox.scan"
EXPIRY_SCAN_TASK = "eximflow.approvals.expiry_scan"

celery_app.conf.beat_schedule.update(
    {
        # Sub-minute: automatic actions leave 30 s after they are proposed (undo window).
        "outbox-scan": {"task": OUTBOX_SCAN_TASK, "schedule": 5.0},
        # Approval expiry timers fire through the timer dispatcher (`approval.expire` handler,
        # attempts + parking, ADR 0042); the expiry scan task stays for manual runs.
    }
)


@celery_app.task(base=SystemTask, name=OUTBOX_SCAN_TASK)
def scan_outbox() -> int:
    settings = get_settings()
    return run_async(
        approval_jobs.fan_out_outbox(
            SessionFactory, get_task_queue(), max_tenants=settings.outbox_max_tenants_per_scan
        )
    )


@celery_app.task(base=TenantTask, name=approval_jobs.DISPATCH_TASK)
def dispatch_tenant() -> int:
    ctx = tenancy.current()
    report = run_async(
        approval_jobs.dispatch_outbox(
            SessionFactory,
            ctx.tenant_id,
            sender=get_messaging_sender(),
            limiter=get_rate_limiter(),
            settings=get_settings(),
            actions=get_action_senders(),
        )
    )
    return report.sent


@celery_app.task(base=SystemTask, name=EXPIRY_SCAN_TASK)
def scan_expiry() -> int:
    settings = get_settings()
    return run_async(
        approval_jobs.fan_out_expiry(
            SessionFactory, get_task_queue(), max_tenants=settings.outbox_max_tenants_per_scan
        )
    )


@celery_app.task(base=TenantTask, name=approval_jobs.EXPIRE_TASK)
def expire_tenant() -> int:
    return run_async(approval_jobs.expire_approvals(SessionFactory, tenancy.current().tenant_id))
