"""Tracking polls stop for held workspaces (#730, ADR 0761): the scheduler's poll scan
(`due_tracking_poll_tenants`, migration 0792) and the subscription claim skip a held workspace,
its subscriptions keep their past-due `next_poll_at`, and both come back after release."""

from __future__ import annotations

import asyncio
import uuid
from datetime import timedelta

from alembic import command
from alembic.config import Config
from sqlalchemy import text

from app.core import clock
from app.core.platform_ops_constants import PlatformHold
from app.repositories.tracking_unit import tracking_unit
from app.services.workspace_hold_service import WorkspaceHoldService
from tests.integration.conftest import PrivateStack, Workspace
from tests.integration.shipments.helpers import system_ctx
from tests.integration.test_migrations import ROOT
from tests.integration.tracking.support import (
    registry,
    rows,
    seed_shipment,
    subscribe,
    sync_service,
)

T = clock.now().replace(microsecond=0) - timedelta(days=3)
LEASE = timedelta(minutes=15)


async def _hold(ws: Workspace, hold: PlatformHold) -> None:
    await WorkspaceHoldService(ws.sessions).hold(
        ws.tenant_id, hold, reason="synthetic", actor_label="ops:test"
    )


async def _release(ws: Workspace, hold: PlatformHold) -> None:
    await WorkspaceHoldService(ws.sessions).release(
        ws.tenant_id, expected=hold, note=None, actor_label="ops:test"
    )


async def _subscription(ws: Workspace) -> uuid.UUID:
    s = await seed_shipment(ws, at=T - timedelta(days=5))
    sub = await subscribe(ws, s.id, registry(), at=T)
    return sub.id


async def _due_tenants(ws: Workspace) -> list[uuid.UUID]:
    service = sync_service(ws, registry())
    return await service.tenants_with_due_polls(now=clock.now(), max_tenants=1_000_000)


async def _claim(ws: Workspace) -> list[uuid.UUID]:
    async with tracking_unit(system_ctx(ws), ws.sessions) as u:
        claimed = await u.tracking.subscriptions.claim_due(now=clock.now(), limit=10, lease=LEASE)
        return [c.id for c in claimed]


async def _next_poll(ws: Workspace, sub_id: uuid.UUID) -> object:
    (row,) = await rows(
        ws, "SELECT next_poll_at FROM tracking_subscriptions WHERE id = :id", id=sub_id
    )
    return row[0]


async def test_tracking_polls_stop_while_held(ws: Workspace, other_ws: Workspace) -> None:
    mine = await _subscription(ws)
    theirs = await _subscription(other_ws)
    assert {ws.tenant_id, other_ws.tenant_id} <= set(await _due_tenants(ws))
    due_at = await _next_poll(ws, mine)

    await _hold(ws, PlatformHold.SUSPENDED)
    scan = await _due_tenants(ws)
    assert ws.tenant_id not in scan
    assert other_ws.tenant_id in scan  # a neighbour is never held back
    assert await _claim(ws) == []
    assert await _next_poll(ws, mine) == due_at  # unchanged: past due, waiting
    assert await _claim(other_ws) == [theirs]

    await _release(ws, PlatformHold.SUSPENDED)
    assert ws.tenant_id in await _due_tenants(ws)
    assert await _claim(ws) == [mine]
    # Claimed as before: leased.
    assert await _next_poll(ws, mine) > clock.now()


async def test_unheld_workspace_polls_as_before(ws: Workspace) -> None:
    mine = await _subscription(ws)
    assert ws.tenant_id in await _due_tenants(ws)
    assert await _claim(ws) == [mine]


async def _poll_function(stack: PrivateStack) -> str:
    async with stack.owner_engine.connect() as conn:
        return str(
            (
                await conn.execute(
                    text(
                        "SELECT pg_get_functiondef(oid) FROM pg_proc "
                        "WHERE proname = 'due_tracking_poll_tenants'"
                    )
                )
            ).scalar_one()
        )


async def test_migration_0792_poll_scan(private_stack: PrivateStack) -> None:
    body = await _poll_function(private_stack)
    assert "platform_hold IS NOT NULL" in body
    assert "SECURITY DEFINER" in body

    cfg = Config(str(ROOT / "alembic.ini"))
    cfg.attributes["dsn"] = private_stack.settings.postgres_migrate_dsn
    await asyncio.to_thread(command.downgrade, cfg, "0707")
    try:
        previous = await _poll_function(private_stack)
        # 0057's definition is back.
        assert "platform_hold" not in previous
        assert "GROUP BY tenant_id" in previous
        assert "ORDER BY min(next_poll_at), tenant_id" in previous
    finally:
        await asyncio.to_thread(command.upgrade, cfg, "head")
    assert "platform_hold IS NOT NULL" in await _poll_function(private_stack)
