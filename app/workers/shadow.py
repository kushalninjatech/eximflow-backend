"""Shadow mode tasks (ADR 0210 §6, ADR 0212). Thin wrappers around `app.services.shadow`.

Beat (cell level, fan out one tenant task per active tenant):
- `eximflow.shadow.compare` (nightly): compare pending shadow runs with what people did, then
  roll the day's metrics up;
- `eximflow.shadow.rollup` (nightly, later): recompute the daily metrics again (catches runs
  compared after the first rollup);
- `eximflow.shadow.retention` (daily): delete shadow runs older than `SHADOW_RETENTION_DAYS`.

Event-driven (tenant, `ai_fast`): the payment suggestion and the freight quote reading that a
person would have asked for, run in shadow.
"""

from __future__ import annotations

import uuid
from contextlib import AbstractAsyncContextManager

from celery.schedules import crontab

from app.ai.readers.freight_quote import FreightQuoteReader
from app.ai.readers.payment_advice import PaymentAdviceReader
from app.ai.router.factory import build_model_router
from app.clients.queue.factory import get_task_queue
from app.clients.storage.factory import get_storage
from app.core import clock, tenancy
from app.core.tenancy import TenantContext
from app.db.session import SessionMaker
from app.repositories.ai_run import AIRunRepositories, ai_run_repositories
from app.services.ai_run_service import AIRunService
from app.services.intake_graph import SHADOW_PAYMENT_ADVICE_TASK
from app.services.shadow.compare import (
    COMPARE_TENANT_TASK,
    ROLLUP_TENANT_TASK,
    ShadowCompareService,
    ShadowSettings,
)
from app.services.shadow.jobs import ShadowJobs
from app.workers.base import SystemTask, TenantTask
from app.workers.celery_app import celery_app
from app.workers.ingest import SHADOW_FREIGHT_QUOTE_TASK
from app.workers.runner import run_async
from app.workers.tasks import session_factory

COMPARE_TASK = "eximflow.shadow.compare"
ROLLUP_TASK = "eximflow.shadow.rollup"
RETENTION_TASK = "eximflow.shadow.retention"

celery_app.conf.beat_schedule.update(
    {
        "shadow-compare": {"task": COMPARE_TASK, "schedule": crontab(minute=23, hour=1)},
        "shadow-rollup": {"task": ROLLUP_TASK, "schedule": crontab(minute=11, hour=4)},
        "shadow-retention": {"task": RETENTION_TASK, "schedule": crontab(minute=47, hour=2)},
    }
)


def _compare() -> ShadowCompareService:
    return ShadowCompareService(session_factory(), ShadowSettings.from_config())


def build_shadow_jobs(sessions: SessionMaker | None = None) -> ShadowJobs:
    db = sessions or session_factory()

    def scope(ctx: TenantContext) -> AbstractAsyncContextManager[AIRunRepositories]:
        return ai_run_repositories(ctx, db)

    router = build_model_router(AIRunService(scope))
    return ShadowJobs(
        db,
        storage=get_storage(),
        payment_reader=PaymentAdviceReader(router),
        freight_reader=FreightQuoteReader(router),
    )


@celery_app.task(base=SystemTask, name=COMPARE_TASK)
def compare_scan() -> int:
    return run_async(_compare().fan_out(get_task_queue(), COMPARE_TENANT_TASK))


@celery_app.task(base=TenantTask, name=COMPARE_TENANT_TASK)
def compare_tenant() -> int:
    async def body() -> int:
        service = _compare()
        ctx = tenancy.current()
        report = await service.compare_tenant(ctx, now=clock.now())
        await service.rollup_tenant(ctx, now=clock.now())
        return report.compared

    return run_async(body())


@celery_app.task(base=SystemTask, name=ROLLUP_TASK)
def rollup_scan() -> int:
    return run_async(_compare().fan_out(get_task_queue(), ROLLUP_TENANT_TASK))


@celery_app.task(base=TenantTask, name=ROLLUP_TENANT_TASK)
def rollup_tenant() -> int:
    return run_async(_compare().rollup_tenant(tenancy.current(), now=clock.now()))


@celery_app.task(base=SystemTask, name=RETENTION_TASK)
def retention() -> int:
    return run_async(_compare().purge(now=clock.now()))


@celery_app.task(base=TenantTask, name=SHADOW_PAYMENT_ADVICE_TASK)
def payment_advice(message_id: str) -> bool:
    ref = run_async(build_shadow_jobs().payment_advice(tenancy.current(), uuid.UUID(message_id)))
    return ref is not None


@celery_app.task(base=TenantTask, name=SHADOW_FREIGHT_QUOTE_TASK)
def freight_quote(quote_id: str, message_id: str) -> bool:
    ref = run_async(
        build_shadow_jobs().freight_quote(
            tenancy.current(), uuid.UUID(quote_id), uuid.UUID(message_id)
        )
    )
    return ref is not None
