"""Tenant isolation for every table migration 0010 adds: tenant B can't read, change or delete
tenant A's rows, and tenant A can't move a row to tenant B."""

from __future__ import annotations

import uuid

import httpx
import pytest
from sqlalchemy import text
from sqlalchemy.exc import DBAPIError
from sqlalchemy.ext.asyncio import AsyncEngine

from app.core.constants import ActorType
from app.core.tenancy import TenantContext
from app.db.session import tenant_session
from tests.integration.conftest import Workspace
from tests.integration.shipments.conftest import (
    TASKS,
    URL,
    add_booking,
    add_line,
    make_shipment,
    task_body,
)

TABLES = (
    "shipments",
    "shipment_lines",
    "bookings",
    "containers",
    "container_contents",
    "milestones",
    "tasks",
    "view_preferences",
    "saved_views",
    "shipment_track_changes",
)
# Append-only tables without `created_at`: the time column the write attempts touch.
TIME_COLUMN = {"shipment_track_changes": "at"}


def ctx(ws: Workspace) -> TenantContext:
    return TenantContext(tenant_id=ws.tenant_id, actor_type=ActorType.SYSTEM)


async def _seed(client: httpx.AsyncClient, ws: Workspace) -> None:
    """One row in every table for `ws`."""
    s = await make_shipment(client, ws)
    sid = s["id"]
    line = await add_line(client, ws, sid)
    await add_booking(client, ws, sid)
    c = (
        await client.post(
            f"{URL}/{sid}/containers",
            json={"container_number": "CSQU3054383"},
            headers=ws.headers(),
        )
    ).json()
    r = await client.post(
        f"{URL}/{sid}/containers/{c['id']}/contents",
        json={"shipment_line_id": line["id"], "packages_count": 10},
        headers=ws.headers(),
    )
    assert r.status_code == 201, r.text
    r = await client.post(
        f"{URL}/{sid}/milestones",
        json={"code": "CARGO_READY", "planned_at": "2030-01-01T00:00:00Z"},
        headers=ws.headers(),
    )
    assert r.status_code == 200
    assert (
        await client.post(TASKS, json=task_body(sid, title="x"), headers=ws.headers())
    ).status_code == 201
    assert (
        await client.post(
            f"{URL}/{sid}/transitions",
            json={"track": "documents", "to": "in_progress"},
            headers=ws.headers(),
        )
    ).status_code == 200
    assert (
        await client.put(
            "/api/v1/me/view-preferences/shipments", json={"layout": "board"}, headers=ws.headers()
        )
    ).status_code == 200
    assert (
        await client.post(
            "/api/v1/saved-views", json={"page": "shipments", "name": "v"}, headers=ws.headers()
        )
    ).status_code == 201


async def _one_id(ws: Workspace, table: str) -> uuid.UUID:
    async with tenant_session(ctx(ws), ws.sessions) as s:
        row = (await s.execute(text(f"SELECT id FROM {table} LIMIT 1"))).first()
    assert row is not None, table
    return uuid.UUID(str(row[0]))


@pytest.mark.parametrize("table", TABLES)
async def test_other_tenant_cannot_read_or_write(
    client: httpx.AsyncClient, ws: Workspace, other_ws: Workspace, table: str
) -> None:
    await _seed(client, ws)
    row_id = await _one_id(ws, table)

    async with tenant_session(ctx(other_ws), other_ws.sessions) as s:
        params = {"id": row_id}
        seen = (
            await s.execute(text(f"SELECT count(*) FROM {table} WHERE id = :id"), params)
        ).scalar_one()
        assert seen == 0
        updated = await s.execute(
            text(
                f"UPDATE {table} SET {TIME_COLUMN.get(table, 'created_at')} = now() WHERE id = :id"
            ),
            params,
        )
        assert updated.rowcount == 0
        deleted = await s.execute(text(f"DELETE FROM {table} WHERE id = :id"), params)
        assert deleted.rowcount == 0

    # Still there for its owner.
    assert await _one_id(ws, table) == row_id


@pytest.mark.parametrize("table", TABLES)
async def test_a_row_cannot_be_moved_to_another_tenant(
    client: httpx.AsyncClient, ws: Workspace, other_ws: Workspace, table: str
) -> None:
    await _seed(client, ws)
    row_id = await _one_id(ws, table)
    with pytest.raises(DBAPIError, match="row-level security"):
        async with tenant_session(ctx(ws), ws.sessions) as s:
            await s.execute(
                text(f"UPDATE {table} SET tenant_id = :t WHERE id = :id"),
                {"t": other_ws.tenant_id, "id": row_id},
            )


@pytest.mark.parametrize("table", TABLES)
async def test_app_role_sees_nothing_without_a_tenant(app_engine: AsyncEngine, table: str) -> None:
    async with app_engine.connect() as conn:
        assert (await conn.execute(text(f"SELECT count(*) FROM {table}"))).scalar_one() == 0
