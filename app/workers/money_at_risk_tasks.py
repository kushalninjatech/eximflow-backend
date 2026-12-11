"""Money-at-risk snapshot (#661, ADR 0701). Thin wrappers around `MoneyAtRiskSnapshot`: beat fans
out one task per active workspace each night; each upserts the live items and resolves the ones
no longer produced (recovered, lost, cleared). Idempotent: a second run changes nothing."""

from __future__ import annotations

from contextlib import AbstractAsyncContextManager

from celery.schedules import crontab

from app.ai.router.factory import build_model_router
from app.clients.queue.factory import get_task_queue
from app.core import clock, tenancy
from app.core.money_at_risk_constants import (
    MONEY_AT_RISK_SNAPSHOT_TASK,
    MONEY_AT_RISK_TENANT_TASK,
)
from app.core.tenancy import TenantContext
from app.repositories.ai_run import AIRunRepositories, ai_run_repositories
from app.services.ai_run_service import AIRunService
from app.services.money_at_risk import MoneyAtRiskSnapshot
from app.services.money_at_risk.ai import MoneyAtRiskModelCalls
from app.workers.base import SystemTask, TenantTask
from app.workers.celery_app import celery_app
from app.workers.runner import run_async
from app.workers.tasks import session_factory

celery_app.conf.beat_schedule.update(
    {
        "money-at-risk-snapshot": {
            "task": MONEY_AT_RISK_SNAPSHOT_TASK,
            "schedule": crontab(minute=41, hour=2),
        },
    }
)


def _snapshot() -> MoneyAtRiskSnapshot:
    return MoneyAtRiskSnapshot(session_factory())


# --- #671: each workspace's snapshot ranks its open items (the router records its own ai_runs).
def _ranking_snapshot() -> MoneyAtRiskSnapshot:
    sessions = session_factory()

    def scope(ctx: TenantContext) -> AbstractAsyncContextManager[AIRunRepositories]:
        return ai_run_repositories(ctx, sessions)

    router = build_model_router(AIRunService(scope))
    snapshot = MoneyAtRiskSnapshot(sessions)
    snapshot.ai = MoneyAtRiskModelCalls(router)
    return snapshot


@celery_app.task(base=SystemTask, name=MONEY_AT_RISK_SNAPSHOT_TASK)
def snapshot_scan() -> int:
    return run_async(_snapshot().fan_out(get_task_queue()))


@celery_app.task(base=TenantTask, name=MONEY_AT_RISK_TENANT_TASK)
def snapshot_tenant() -> int:
    report = run_async(_ranking_snapshot().snapshot_tenant(tenancy.current(), now=clock.now()))
    return report.items
