"""Tenant isolation for the tables migration 0120 adds (ADR 0211): another workspace can't read,
change or delete a case, a link or a turn (the turns' partitions included), nor move a row to
itself; the app role sees nothing without a tenant."""

from __future__ import annotations

import uuid

import pytest
from sqlalchemy import text
from sqlalchemy.exc import DBAPIError
from sqlalchemy.ext.asyncio import AsyncEngine

from app.ai.desks.runtime import DeskRuntime
from app.core.desk_constants import TurnTrigger
from app.db.session import tenant_session
from tests.desk_support import ProbeDesk, one_task
from tests.integration.conftest import Workspace
from tests.integration.desks.support import case_of, system
from tests.integration.shipments.helpers import create_shipment

TABLES = ("desk_cases", "desk_case_links", "desk_turns")


async def _seed(ws: Workspace, runtime: DeskRuntime, probe: ProbeDesk) -> None:
    """A case (opened by creating a shipment), its subject link and one turn."""
    probe.plan = one_task()
    shipment = await create_shipment(ws)
    case = await case_of(ws, shipment.id)
    assert case is not None
    await runtime.run_turn(system(ws), case.id, trigger=TurnTrigger.TIMER)


async def _one_id(ws: Workspace, table: str) -> uuid.UUID:
    async with tenant_session(system(ws), ws.sessions) as s:
        row = (await s.execute(text(f"SELECT id FROM {table} LIMIT 1"))).first()
    assert row is not None, table
    return uuid.UUID(str(row[0]))


@pytest.mark.parametrize("table", TABLES)
async def test_other_tenant_cannot_read_or_write(
    ws: Workspace,
    other_ws: Workspace,
    runtime: DeskRuntime,
    probe: ProbeDesk,
    table: str,
) -> None:
    await _seed(ws, runtime, probe)
    row_id = await _one_id(ws, table)
    async with tenant_session(system(other_ws), other_ws.sessions) as s:
        params = {"id": row_id}
        seen = (
            await s.execute(text(f"SELECT count(*) FROM {table} WHERE id = :id"), params)
        ).scalar_one()
        assert seen == 0
        updated = await s.execute(
            text(f"UPDATE {table} SET created_at = created_at WHERE id = :id"), params
        )
        assert updated.rowcount == 0
        deleted = await s.execute(text(f"DELETE FROM {table} WHERE id = :id"), params)
        assert deleted.rowcount == 0
    assert await _one_id(ws, table) == row_id


@pytest.mark.parametrize("table", TABLES)
async def test_a_row_cannot_be_moved_to_another_tenant(
    ws: Workspace,
    other_ws: Workspace,
    runtime: DeskRuntime,
    probe: ProbeDesk,
    table: str,
) -> None:
    await _seed(ws, runtime, probe)
    row_id = await _one_id(ws, table)
    with pytest.raises(DBAPIError, match="row-level security"):
        async with tenant_session(system(ws), ws.sessions) as s:
            await s.execute(
                text(f"UPDATE {table} SET tenant_id = :t WHERE id = :id"),
                {"t": other_ws.tenant_id, "id": row_id},
            )


@pytest.mark.parametrize("table", [*TABLES, "desk_turns_default"])
async def test_app_role_sees_nothing_without_a_tenant(app_engine: AsyncEngine, table: str) -> None:
    async with app_engine.connect() as conn:
        if table.endswith("_default"):
            # The app role has no grant on a partition itself: it reads through the parent.
            with pytest.raises(DBAPIError, match="permission denied"):
                await conn.execute(text(f"SELECT count(*) FROM {table}"))
            return
        assert (await conn.execute(text(f"SELECT count(*) FROM {table}"))).scalar_one() == 0


async def test_turn_partitions_have_forced_rls(owner_engine: AsyncEngine) -> None:
    async with owner_engine.connect() as conn:
        rows = (
            await conn.execute(
                text(
                    "SELECT c.relname, c.relrowsecurity, c.relforcerowsecurity FROM pg_class c"
                    " WHERE c.relname LIKE 'desk_turns_%' AND c.relkind = 'r'"
                )
            )
        ).all()
    assert rows
    assert all(r[1] and r[2] for r in rows), rows
