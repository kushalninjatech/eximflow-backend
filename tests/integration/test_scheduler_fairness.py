"""The scheduler's due-work lookups are capped per scan; the most overdue tenants go first, so no
tenant is passed over scan after scan once more tenants than the cap have due work (0057).

The session database is shared: each test dates its work long before any other test's, and resolves
it when done, so scans in other tests never see it."""

from __future__ import annotations

import uuid
from collections.abc import AsyncIterator
from datetime import UTC, datetime, timedelta
from typing import Any

import pytest
from sqlalchemy import text

from app.core.constants import ActorType
from app.core.tenancy import TenantContext
from app.db.session import system_session, tenant_session
from app.repositories.reliability import OutboxRepository, TimerRepository
from app.repositories.tracking import TrackingSubscriptionRepository
from tests.integration.conftest import Workspace, WorkspaceFactory
from tests.integration.tracking.support import registry, seed_shipment, subscribe

BASE = datetime(1999, 1, 4, 9, 0, tzinfo=UTC)
SCAN_AT = BASE + timedelta(hours=3)
# The last-created workspace has the oldest due work.
DUE = (BASE + timedelta(hours=2), BASE + timedelta(hours=1), BASE)


def ctx(ws: Workspace) -> TenantContext:
    return TenantContext(tenant_id=ws.tenant_id, actor_type=ActorType.SYSTEM)


async def execute(ws: Workspace, sql: str, **params: Any) -> None:
    async with tenant_session(ctx(ws), ws.sessions) as s:
        await s.execute(text(sql), params)


@pytest.fixture
async def abc(make_workspace: WorkspaceFactory) -> AsyncIterator[tuple[Workspace, ...]]:
    # Created in this order, so the last one has the largest (time-ordered) tenant id: an
    # unordered DISTINCT tends to serve it last.
    workspaces = tuple([await make_workspace() for _ in range(3)])
    try:
        yield workspaces
    finally:
        for ws in workspaces:
            await execute(ws, "UPDATE timers SET status = 'cancelled' WHERE status = 'pending'")
            await execute(ws, "UPDATE outbox SET status = 'cancelled' WHERE status = 'pending'")
            await execute(ws, "UPDATE tracking_subscriptions SET next_poll_at = NULL")


async def schedule_timers(workspaces: tuple[Workspace, ...]) -> None:
    for ws, due in zip(workspaces, DUE, strict=True):
        async with tenant_session(ctx(ws), ws.sessions) as s:
            await TimerRepository(s).schedule(
                tenant_id=ws.tenant_id,
                kind="fairness",
                subject_type="x",
                subject_id=uuid.uuid4(),
                due_at=due,
            )


async def test_timer_scan_serves_the_most_overdue_tenants_first(
    abc: tuple[Workspace, ...],
) -> None:
    a, b, c = abc
    await schedule_timers(abc)
    async with system_session(a.sessions) as s:
        repo = TimerRepository(s)
        assert await repo.tenants_with_due(now=SCAN_AT, max_tenants=1) == [c.tenant_id]
        assert await repo.tenants_with_due(now=SCAN_AT, max_tenants=2) == [c.tenant_id, b.tenant_id]
        everyone = await repo.tenants_with_due(now=SCAN_AT, max_tenants=3)
    assert everyone == [c.tenant_id, b.tenant_id, a.tenant_id]


async def test_a_served_tenant_moves_back_so_the_next_one_gets_its_turn(
    abc: tuple[Workspace, ...],
) -> None:
    a, b, c = abc
    await schedule_timers(abc)
    served: list[uuid.UUID] = []
    for _ in range(3):
        async with system_session(a.sessions) as s:
            (tenant_id,) = await TimerRepository(s).tenants_with_due(now=SCAN_AT, max_tenants=1)
        served.append(tenant_id)
        # The tenant's worker runs its due timers.
        ws = next(w for w in abc if w.tenant_id == tenant_id)
        await execute(ws, "UPDATE timers SET status = 'fired' WHERE kind = 'fairness'")
    assert served == [c.tenant_id, b.tenant_id, a.tenant_id]


async def test_outbox_scan_serves_the_longest_waiting_tenants_first(
    abc: tuple[Workspace, ...],
) -> None:
    a, b, c = abc
    for ws, due in zip(abc, DUE, strict=True):
        async with tenant_session(ctx(ws), ws.sessions) as s:
            await OutboxRepository(s).enqueue(
                tenant_id=ws.tenant_id,
                kind="email.send",
                payload={},
                idempotency_key=f"fairness-{ws.tenant_id}",
                now=due,
            )
    async with system_session(a.sessions) as s:
        repo = OutboxRepository(s)
        assert await repo.tenants_with_due(now=SCAN_AT, max_tenants=1) == [c.tenant_id]
        everyone = await repo.tenants_with_due(now=SCAN_AT, max_tenants=3)
    assert everyone == [c.tenant_id, b.tenant_id, a.tenant_id]


async def test_tracking_poll_scan_serves_the_longest_waiting_tenants_first(
    abc: tuple[Workspace, ...],
) -> None:
    a, b, c = abc
    reg = registry()
    at = datetime(2031, 3, 3, 8, tzinfo=UTC)
    for ws, due in zip(abc, DUE, strict=True):
        shipment = await seed_shipment(ws, at=at - timedelta(days=5))
        sub = await subscribe(ws, shipment.id, reg, at=at)
        await execute(
            ws,
            "UPDATE tracking_subscriptions SET next_poll_at = :due WHERE id = :id",
            due=due,
            id=sub.id,
        )
    async with system_session(a.sessions) as s:
        repo = TrackingSubscriptionRepository(s)
        assert await repo.tenants_with_due_polls(now=SCAN_AT, max_tenants=1) == [c.tenant_id]
        everyone = await repo.tenants_with_due_polls(now=SCAN_AT, max_tenants=3)
    assert everyone == [c.tenant_id, b.tenant_id, a.tenant_id]
