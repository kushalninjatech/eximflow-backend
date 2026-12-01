"""Tenant isolation for every table migration 0052 adds: tenant B can't read, change or delete
tenant A's rows, tenant A can't move a row to tenant B, and without a tenant nothing shows."""

from __future__ import annotations

import uuid

import httpx
import pytest
from sqlalchemy import text
from sqlalchemy.exc import DBAPIError
from sqlalchemy.ext.asyncio import AsyncEngine

from app.db.session import tenant_session
from tests.integration.conftest import Workspace
from tests.integration.execution.conftest import (
    URL,
    booked,
    call,
    container,
    later,
    make_party,
)
from tests.integration.shipments.helpers import system_ctx

TABLES = (
    "booking_rollovers",
    "milestone_revisions",
    "vgm_declarations",
    "packing_lists",
    "packing_list_packages",
    "transport_documents",
    "party_document_requirements",
)
TIME_COLUMN = {"milestone_revisions": "revised_at"}


async def _seed(client: httpx.AsyncClient, ws: Workspace) -> None:
    """One row in every table for `ws`."""
    w = await booked(client, ws)
    sid, b = w["id"], w["booking"]
    await call(
        client,
        ws,
        "POST",
        f"{URL}/{sid}/bookings/{b['id']}/rollover",
        {"vessel_name": "SYN BLUE", "voyage_no": "1E", "etd": later(20), "reason": "Rolled"},
    )
    m = await call(
        client, ws, "POST", f"{URL}/{sid}/milestones", {"code": "ARRIVED", "planned_at": later(40)}
    )
    await call(client, ws, "PATCH", f"{URL}/{sid}/milestones/{m['id']}", {"planned_at": later(41)})
    c = await container(client, ws, sid, "CSQU3054383")
    await call(
        client,
        ws,
        "POST",
        f"{URL}/{sid}/containers/{c['id']}/vgm",
        {"method": "method_1", "verified_gross_mass": "12000", "signatory": {"name": "A Person"}},
        code=201,
    )
    await call(
        client,
        ws,
        "PUT",
        f"{URL}/{sid}/packing-list",
        {"packages": [{"shipment_line_id": w["line"]["id"], "package_from": 1, "package_to": 800}]},
    )
    await call(client, ws, "POST", f"{URL}/{sid}/transport-documents", {}, code=201)
    party = await make_party(client, ws)
    await call(
        client,
        ws,
        "POST",
        f"/api/v1/parties/{party}/document-requirements",
        {"document_type_code": "COO"},
        code=201,
    )


async def _one_id(ws: Workspace, table: str) -> uuid.UUID:
    async with tenant_session(system_ctx(ws), ws.sessions) as s:
        row = (await s.execute(text(f"SELECT id FROM {table} LIMIT 1"))).first()
    assert row is not None, table
    return uuid.UUID(str(row[0]))


@pytest.mark.parametrize("table", TABLES)
async def test_other_tenant_cannot_read_or_write(
    client: httpx.AsyncClient, ws: Workspace, other_ws: Workspace, table: str
) -> None:
    await _seed(client, ws)
    row_id = await _one_id(ws, table)
    async with tenant_session(system_ctx(other_ws), other_ws.sessions) as s:
        params = {"id": row_id}
        seen = (
            await s.execute(text(f"SELECT count(*) FROM {table} WHERE id = :id"), params)
        ).scalar_one()
        assert seen == 0
        column = TIME_COLUMN.get(table, "created_at")
        updated = await s.execute(
            text(f"UPDATE {table} SET {column} = now() WHERE id = :id"), params
        )
        assert updated.rowcount == 0
        deleted = await s.execute(text(f"DELETE FROM {table} WHERE id = :id"), params)
        assert deleted.rowcount == 0
    assert await _one_id(ws, table) == row_id


@pytest.mark.parametrize("table", TABLES)
async def test_a_row_cannot_be_moved_to_another_tenant(
    client: httpx.AsyncClient, ws: Workspace, other_ws: Workspace, table: str
) -> None:
    await _seed(client, ws)
    row_id = await _one_id(ws, table)
    with pytest.raises(DBAPIError, match="row-level security"):
        async with tenant_session(system_ctx(ws), ws.sessions) as s:
            await s.execute(
                text(f"UPDATE {table} SET tenant_id = :t WHERE id = :id"),
                {"t": other_ws.tenant_id, "id": row_id},
            )


@pytest.mark.parametrize("table", TABLES)
async def test_app_role_sees_nothing_without_a_tenant(app_engine: AsyncEngine, table: str) -> None:
    async with app_engine.connect() as conn:
        assert (await conn.execute(text(f"SELECT count(*) FROM {table}"))).scalar_one() == 0
