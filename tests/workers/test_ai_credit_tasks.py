"""Celery wiring for the AI credits monthly cycle (#707): the hourly beat entry and thin tasks."""

from __future__ import annotations

import uuid
from datetime import datetime
from decimal import Decimal
from typing import Any

import pytest
from celery.schedules import crontab

from app.clients.queue.fake import FakeTaskQueue
from app.core.constants import ActorType
from app.core.tenancy import NoTenantContextError, TenantContext
from app.services.early_access_service import (
    CYCLE_SCAN_TASK,
    CYCLE_TENANT_TASK,
    CycleResult,
)
from app.workers import ai_credit_tasks
from app.workers.base import TENANT_KWARG
from app.workers.celery_app import celery_app


class FakeCycle:
    seen: list[Any] = []  # noqa: RUF012 - test recorder

    def __init__(self, sessions: object) -> None:
        pass

    async def fan_out(self, queue: object) -> int:
        return 3

    async def cycle_tenant(self, tenant_id: uuid.UUID, *, now: datetime) -> CycleResult:
        FakeCycle.seen.append(tenant_id)
        return CycleResult(Decimal(1500), Decimal(0), created_subscription=True)


@pytest.fixture(autouse=True)
def fake(monkeypatch: pytest.MonkeyPatch) -> None:
    FakeCycle.seen = []
    monkeypatch.setattr(ai_credit_tasks, "EarlyAccessCycle", FakeCycle)
    monkeypatch.setattr(ai_credit_tasks, "get_task_queue", FakeTaskQueue)


def test_beat_runs_the_cycle_hourly_at_minute_7() -> None:
    entry = celery_app.conf.beat_schedule["ai-credits-cycle"]
    assert entry["task"] == CYCLE_SCAN_TASK == "eximflow.ai_credits.cycle_scan"
    assert entry["schedule"] == crontab(minute=7)
    assert CYCLE_SCAN_TASK in celery_app.tasks
    assert CYCLE_TENANT_TASK in celery_app.tasks
    assert CYCLE_TENANT_TASK == "eximflow.ai_credits.cycle_tenant"


def test_scan_fans_out_and_the_tenant_task_needs_its_tenant() -> None:
    assert ai_credit_tasks.cycle_scan() == 3
    with pytest.raises(NoTenantContextError):
        ai_credit_tasks.cycle_tenant()
    ctx = TenantContext(tenant_id=uuid.uuid4(), actor_type=ActorType.SYSTEM)
    assert ai_credit_tasks.cycle_tenant(**{TENANT_KWARG: ctx.model_dump(mode="json")}) == "1500"
    assert FakeCycle.seen == [ctx.tenant_id]
