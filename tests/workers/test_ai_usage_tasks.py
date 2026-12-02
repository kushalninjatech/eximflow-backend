"""Celery wiring for the AI usage rollup (ADR 0214): the nightly beat entry and thin tasks."""

from __future__ import annotations

import uuid
from datetime import datetime
from typing import Any

import pytest

from app.clients.queue.fake import FakeTaskQueue
from app.core.constants import ActorType
from app.core.tenancy import NoTenantContextError, TenantContext
from app.schemas.ai_usage import RollupReport
from app.services.ai_usage_service import ROLLUP_TENANT_TASK
from app.workers import ai_usage_tasks
from app.workers.base import TENANT_KWARG
from app.workers.celery_app import celery_app


class FakeRollup:
    seen: list[Any] = []  # noqa: RUF012 - test recorder

    def __init__(self, sessions: object) -> None:
        pass

    async def fan_out(self, queue: object) -> int:
        return 4

    async def rollup_tenant(self, ctx: TenantContext, *, now: datetime) -> RollupReport:
        FakeRollup.seen.append(ctx.tenant_id)
        return RollupReport(rows=6, drifted=0)


@pytest.fixture(autouse=True)
def fake(monkeypatch: pytest.MonkeyPatch) -> None:
    FakeRollup.seen = []
    monkeypatch.setattr(ai_usage_tasks, "AIUsageRollup", FakeRollup)
    monkeypatch.setattr(ai_usage_tasks, "get_task_queue", FakeTaskQueue)


def test_beat_runs_the_rollup_nightly() -> None:
    entry = celery_app.conf.beat_schedule["ai-usage-rollup"]
    assert entry["task"] == ai_usage_tasks.ROLLUP_SCAN_TASK
    assert ai_usage_tasks.ROLLUP_SCAN_TASK in celery_app.tasks
    assert ROLLUP_TENANT_TASK in celery_app.tasks


def test_scan_fans_out_and_the_tenant_task_needs_its_tenant() -> None:
    assert ai_usage_tasks.rollup_scan() == 4
    with pytest.raises(NoTenantContextError):
        ai_usage_tasks.rollup_tenant()
    ctx = TenantContext(tenant_id=uuid.uuid4(), actor_type=ActorType.SYSTEM)
    assert ai_usage_tasks.rollup_tenant(**{TENANT_KWARG: ctx.model_dump(mode="json")}) == 6
    assert FakeRollup.seen == [ctx.tenant_id]
