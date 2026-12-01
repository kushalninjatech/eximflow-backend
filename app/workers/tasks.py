from __future__ import annotations

from app.core import tenancy
from app.workers.base import TenantTask
from app.workers.celery_app import celery_app


@celery_app.task(base=TenantTask, name="eximflow.ping")
def ping() -> str:
    """Smoke test: proves a task runs with its tenant context."""
    return str(tenancy.current().tenant_id)


# Registers the approval/outbox tasks and their beat schedule (autodiscovery imports this module).
from app.workers import approval_tasks  # noqa: E402, F401
