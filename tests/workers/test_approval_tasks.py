"""Celery wrappers for the outbox dispatcher and approval expiry: thin, tenant-scoped, scheduled."""

from __future__ import annotations

import uuid
from typing import Any

import pytest

from app.core.constants import ActorType
from app.core.tenancy import NoTenantContextError, TenantContext
from app.services import approval_jobs
from app.services.outbox_dispatcher import DispatchReport
from app.workers import approval_tasks
from app.workers.base import TENANT_KWARG
from app.workers.celery_app import celery_app


def test_beat_schedules_both_scans() -> None:
    schedule = celery_app.conf.beat_schedule
    assert schedule["outbox-scan"]["task"] == "eximflow.outbox.scan"
    assert schedule["outbox-scan"]["schedule"] <= 10
    # Approval expiry runs through the timer dispatcher (ADR 0042), not a second claimer.
    assert "approval-expiry-scan" not in schedule
    for name in (
        "eximflow.outbox.scan",
        "eximflow.outbox.dispatch_tenant",
        "eximflow.approvals.expiry_scan",
        "eximflow.approvals.expire_tenant",
    ):
        assert name in celery_app.tasks


def test_tenant_tasks_refuse_to_run_without_a_tenant() -> None:
    with pytest.raises(NoTenantContextError):
        approval_tasks.dispatch_tenant()
    with pytest.raises(NoTenantContextError):
        approval_tasks.expire_tenant()


def test_dispatch_task_runs_for_its_tenant(monkeypatch: pytest.MonkeyPatch) -> None:
    seen: dict[str, Any] = {}

    async def fake_dispatch(
        sessions: object, tenant_id: uuid.UUID, **kwargs: Any
    ) -> DispatchReport:
        seen["tenant"] = tenant_id
        seen.update(kwargs)
        return DispatchReport(sent=3)

    monkeypatch.setattr(approval_jobs, "dispatch_outbox", fake_dispatch)
    ctx = TenantContext(tenant_id=uuid.uuid4(), actor_type=ActorType.SYSTEM)
    assert approval_tasks.dispatch_tenant(**{TENANT_KWARG: ctx.model_dump(mode="json")}) == 3
    assert seen["tenant"] == ctx.tenant_id
    assert {"sender", "limiter", "settings"} <= set(seen)


def test_expire_task_runs_for_its_tenant(monkeypatch: pytest.MonkeyPatch) -> None:
    async def fake_expire(sessions: object, tenant_id: uuid.UUID) -> int:
        return 2

    monkeypatch.setattr(approval_jobs, "expire_approvals", fake_expire)
    ctx = TenantContext(tenant_id=uuid.uuid4(), actor_type=ActorType.SYSTEM)
    assert approval_tasks.expire_tenant(**{TENANT_KWARG: ctx.model_dump(mode="json")}) == 2


@pytest.mark.parametrize(
    ("task", "job"),
    [
        (approval_tasks.scan_outbox, "fan_out_outbox"),
        (approval_tasks.scan_expiry, "fan_out_expiry"),
    ],
)
def test_scans_fan_out(monkeypatch: pytest.MonkeyPatch, task: Any, job: str) -> None:
    async def fake(sessions: object, queue: object, *, max_tenants: int) -> int:
        assert max_tenants > 0
        return 7

    monkeypatch.setattr(approval_jobs, job, fake)
    monkeypatch.setattr(approval_tasks, "get_task_queue", lambda: object())
    assert task() == 7
