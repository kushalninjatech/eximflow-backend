from __future__ import annotations

from app.core import tenancy
from app.workers.base import TenantTask
from app.workers.celery_app import celery_app


@celery_app.task(base=TenantTask, name="eximflow.ping")
def ping() -> str:
    """Smoke test: proves a task runs with its tenant context."""
    return str(tenancy.current().tenant_id)


# Task modules register themselves on import; Celery autodiscovers this module only.
from app.workers import documents as _documents  # noqa: E402, F401
