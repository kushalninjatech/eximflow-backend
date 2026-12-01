"""Workspace export and deletion jobs (ADR 0068). Default queue; each run is idempotent."""

from __future__ import annotations

import uuid

from app.clients.storage.factory import get_storage
from app.clients.vectors.factory import get_vector_store
from app.core import tenancy
from app.core.config import get_settings
from app.core.data_rights_constants import DATA_RIGHTS_TASK, DataRightsPhase
from app.db.session import SessionFactory, SessionMaker
from app.db.vectors import VectorRepository
from app.repositories.data_rights import data_rights_scope
from app.services.data_rights_service import DataRightsJobs, data_rights_settings
from app.workers.base import TenantTask
from app.workers.celery_app import celery_app
from app.workers.runner import run_async


def build_jobs(sessions: SessionMaker = SessionFactory) -> DataRightsJobs:
    return DataRightsJobs(
        data_rights_scope(sessions),
        get_storage(),
        VectorRepository(get_vector_store()),
        data_rights_settings(get_settings()),
    )


@celery_app.task(base=TenantTask, name=DATA_RIGHTS_TASK, acks_late=True)
def run_data_rights(request_id: str, phase: str) -> str:
    """Export, purge, retention purge or archive expiry for one request."""
    return run_async(
        build_jobs().run(tenancy.current(), uuid.UUID(request_id), DataRightsPhase(phase))
    )
