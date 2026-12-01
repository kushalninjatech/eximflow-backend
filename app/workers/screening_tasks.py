"""Refreshing the sanctions lists (ADR 0234): a beat task every six hours. Thin wrapper around
`ScreeningListIngestion`; workspaces re-screen through their own timers afterwards (ADR 0235)."""

from __future__ import annotations

from celery.schedules import crontab

from app.clients.screening_lists.factory import get_screening_list_sources
from app.services.screening.ingestion import ScreeningListIngestion
from app.workers.base import SystemTask
from app.workers.celery_app import celery_app
from app.workers.runner import run_async
from app.workers.tasks import session_factory

REFRESH_TASK = "eximflow.screening.refresh_lists"

celery_app.conf.beat_schedule.update(
    {
        # Publishers update when their lists change (several times a week; the US list daily).
        "screening-lists-refresh": {
            "task": REFRESH_TASK,
            "schedule": crontab(minute=23, hour="*/6"),
        },
    }
)


@celery_app.task(base=SystemTask, name=REFRESH_TASK)
def refresh_lists() -> int:
    """Download, read and load every configured list; returns the new versions loaded."""
    report = run_async(
        ScreeningListIngestion(session_factory()).refresh(get_screening_list_sources())
    )
    return len(report.created)
