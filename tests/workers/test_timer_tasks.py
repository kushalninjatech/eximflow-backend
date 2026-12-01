"""Celery wiring for timers: the beat schedule, the scan task and the per-tenant fire task."""

from __future__ import annotations

import uuid
from datetime import datetime
from typing import Any, ClassVar

import pytest

from app.clients.queue.base import TaskQueue
from app.clients.queue.fake import FakeTaskQueue
from app.core.tenancy import NoTenantContextError, TenantContext
from app.services.timer_dispatch_service import FireReport
from app.workers import tasks
from app.workers.base import TENANT_KWARG
from app.workers.celery_app import TIMER_SCAN_INTERVAL_S, celery_app


class FakeDispatch:
    calls: ClassVar[list[tuple[str, Any]]] = []

    def __init__(self, sessions: object) -> None:
        self.sessions = sessions

    async def scan(self, queue: TaskQueue, *, now: datetime) -> int:
        FakeDispatch.calls.append(("scan", now))
        tenant = TenantContext(tenant_id=uuid.uuid4(), actor_type="system")  # type: ignore[arg-type]
        await queue.enqueue("eximflow.timers.fire_due", tenant, {})
        return 1

    async def fire_due(self, ctx: TenantContext, *, now: datetime) -> FireReport:
        FakeDispatch.calls.append(("fire", ctx.tenant_id))
        return FireReport(fired=2, failed=1)


@pytest.fixture
def fake_dispatch(monkeypatch: pytest.MonkeyPatch) -> FakeTaskQueue:
    FakeDispatch.calls = []
    queue = FakeTaskQueue()
    monkeypatch.setattr(tasks, "TimerDispatchService", FakeDispatch)
    monkeypatch.setattr(tasks, "get_task_queue", lambda: queue)
    monkeypatch.setattr(tasks, "session_factory", lambda: object())
    return queue


def test_beat_schedules_the_timer_scan() -> None:
    entry = celery_app.conf.beat_schedule["timers-scan"]
    assert entry["task"] == "eximflow.timers.scan"
    assert entry["schedule"] == TIMER_SCAN_INTERVAL_S == 30.0
    assert "eximflow.timers.scan" in celery_app.tasks
    assert "eximflow.timers.fire_due" in celery_app.tasks


def test_scan_task_fans_out_through_the_queue(fake_dispatch: FakeTaskQueue) -> None:
    assert tasks.scan_due_timers() == 1
    assert [t.task for t in fake_dispatch.enqueued] == ["eximflow.timers.fire_due"]
    assert FakeDispatch.calls[0][0] == "scan"


def test_fire_task_runs_in_its_tenant(
    fake_dispatch: FakeTaskQueue, tenant_a: TenantContext
) -> None:
    fired = tasks.fire_due_timers(**{TENANT_KWARG: tenant_a.model_dump(mode="json")})
    assert fired == 2
    assert FakeDispatch.calls == [("fire", tenant_a.tenant_id)]


def test_fire_task_refuses_to_run_without_a_tenant(fake_dispatch: FakeTaskQueue) -> None:
    with pytest.raises(NoTenantContextError):
        tasks.fire_due_timers()


def test_default_session_factory_is_the_app_one() -> None:
    from app.db.session import SessionFactory

    assert tasks.session_factory() is SessionFactory
