"""List export jobs (ADR 0076). Default queue; a run is idempotent (a finished job is left alone)."""

from __future__ import annotations

import uuid

from app.clients.storage.factory import get_storage
from app.core import tenancy
from app.core.config import get_settings
from app.core.record_constants import EXPORT_TASK
from app.db.session import SessionFactory, SessionMaker
from app.repositories.export import export_scope
from app.services.export_service import ExportJobs, export_settings
from app.workers.base import TenantTask
from app.workers.celery_app import celery_app
from app.workers.runner import run_async


def build_jobs(sessions: SessionMaker = SessionFactory) -> ExportJobs:
    return ExportJobs(export_scope(sessions), get_storage(), export_settings(get_settings()))


@celery_app.task(base=TenantTask, name=EXPORT_TASK, acks_late=True)
def run_export(export_id: str) -> str:
    return run_async(build_jobs().run(tenancy.current(), uuid.UUID(export_id)))
