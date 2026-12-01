"""Celery tasks for the nightly memory jobs (ADR 0060-0061). Thin wrappers around
`app.services.memory_jobs`: beat fans out one task per active tenant."""

from __future__ import annotations

from celery.schedules import crontab

from app.clients.embeddings.factory import get_embeddings
from app.clients.queue.factory import get_task_queue
from app.clients.vectors.factory import get_vector_store
from app.core import tenancy
from app.core.exceptions import ConfigError
from app.db.session import SessionFactory
from app.db.vectors import VectorRepository
from app.services import memory_jobs
from app.services.memory_index import MemoryIndex
from app.workers.base import SystemTask, TenantTask
from app.workers.celery_app import celery_app
from app.workers.runner import run_async

MEMORY_SCAN_TASK = "eximflow.memory.nightly_scan"

celery_app.conf.beat_schedule.update(
    {"memory-nightly": {"task": MEMORY_SCAN_TASK, "schedule": crontab(hour=2, minute=30)}}
)


def _index() -> MemoryIndex | None:
    try:
        embeddings = get_embeddings()
    except ConfigError:
        return None
    return MemoryIndex(VectorRepository(get_vector_store()), embeddings)


@celery_app.task(base=SystemTask, name=MEMORY_SCAN_TASK)
def scan_memory() -> int:
    return run_async(memory_jobs.fan_out_memory_jobs(SessionFactory, get_task_queue()))


@celery_app.task(base=TenantTask, name=memory_jobs.MEMORY_TENANT_TASK)
def run_memory_tenant() -> dict[str, object]:
    report = run_async(
        memory_jobs.run_memory_jobs(SessionFactory, tenancy.current().tenant_id, index=_index())
    )
    return report.model_dump(mode="json")
