"""Tally "Sync now" for a large backfill (#29): queues every finalised record not yet in Tally.
`integrations` queue; idempotent (records that already have a sync item are not candidates)."""

from __future__ import annotations

from app.core import tenancy
from app.db.session import SessionFactory
from app.services.tally.service import TALLY_SYNC_TASK, run_sync_backfill
from app.workers.base import TenantTask
from app.workers.celery_app import celery_app
from app.workers.runner import run_async


@celery_app.task(base=TenantTask, name=TALLY_SYNC_TASK, acks_late=True)
def run_tally_sync() -> int:
    return run_async(run_sync_backfill(tenancy.current(), SessionFactory))
