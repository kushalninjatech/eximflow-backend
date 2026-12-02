"""Celery wiring for maintenance (ADR 0042): beat entries and thin task bodies."""

from __future__ import annotations

import uuid
from datetime import datetime
from typing import Any

import pytest

from app.clients.queue.fake import FakeTaskQueue
from app.core.constants import ActorType
from app.core.tenancy import NoTenantContextError, TenantContext
from app.services.maintenance_service import TENANT_SWEEP_TASK, PurgeReport, SweepReport
from app.services.screening_service import RescreenReport
from app.workers import maintenance
from app.workers.base import TENANT_KWARG
from app.workers.celery_app import celery_app


class FakeMaintenance:
    seen: list[Any] = []  # noqa: RUF012 - test recorder

    def __init__(self, sessions: object) -> None:
        pass

    async def ensure_partitions(self, *, now: datetime) -> dict[str, int]:
        return {"ensure_log_partitions": 2, "ensure_message_partitions": 1}

    async def purge(self, *, now: datetime) -> PurgeReport:
        return PurgeReport(idempotency_keys=3, webhook_events=4)

    async def fan_out(self, queue: object) -> int:
        return 5

    async def sweep_tenant(
        self, ctx: TenantContext, queue: object, *, now: datetime
    ) -> SweepReport:
        FakeMaintenance.seen.append(ctx.tenant_id)
        return SweepReport(risk_changed=1, documents_requeued=2)


class FakeScreening:
    def __init__(self, sessions: object) -> None:
        pass

    async def rescreen_all(self) -> RescreenReport:
        return RescreenReport(screened=9, flagged=[uuid.uuid4(), uuid.uuid4()])


@pytest.fixture(autouse=True)
def fake(monkeypatch: pytest.MonkeyPatch) -> None:
    FakeMaintenance.seen = []
    monkeypatch.setattr(maintenance, "MaintenanceService", FakeMaintenance)
    monkeypatch.setattr(maintenance, "ScreeningService", FakeScreening)
    monkeypatch.setattr(maintenance, "get_task_queue", FakeTaskQueue)


def test_beat_schedules_maintenance() -> None:
    schedule = celery_app.conf.beat_schedule
    assert schedule["maintenance-partitions"]["task"] == maintenance.PARTITIONS_TASK
    assert schedule["maintenance-purge"]["task"] == maintenance.PURGE_TASK
    assert schedule["maintenance-sweep"]["task"] == maintenance.SWEEP_SCAN_TASK
    assert schedule["maintenance-rescreen"]["task"] == maintenance.RESCREEN_TASK
    for name in (
        maintenance.RESCREEN_TASK,
        maintenance.PARTITIONS_TASK,
        maintenance.PURGE_TASK,
        maintenance.SWEEP_SCAN_TASK,
        TENANT_SWEEP_TASK,
    ):
        assert name in celery_app.tasks


def test_cell_tasks_return_counts() -> None:
    assert maintenance.ensure_partitions() == 3
    assert maintenance.purge() == 7
    assert maintenance.sweep_scan() == 5
    assert maintenance.rescreen() == 2


def test_tenant_sweep_needs_and_uses_its_tenant() -> None:
    with pytest.raises(NoTenantContextError):
        maintenance.sweep_tenant()
    ctx = TenantContext(tenant_id=uuid.uuid4(), actor_type=ActorType.SYSTEM)
    assert maintenance.sweep_tenant(**{TENANT_KWARG: ctx.model_dump(mode="json")}) == 3
    assert FakeMaintenance.seen == [ctx.tenant_id]
