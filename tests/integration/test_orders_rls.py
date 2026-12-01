"""Row-level security for every orders table: tenant B can't read, change, delete or insert tenant
A's rows, even with direct SQL as the app role. Plus model/migration parity for migration 0011."""

from __future__ import annotations

import uuid

import httpx
import pytest
from alembic.autogenerate import compare_metadata
from alembic.runtime.migration import MigrationContext
from sqlalchemy import text
from sqlalchemy.engine import Connection
from sqlalchemy.exc import DBAPIError
from sqlalchemy.ext.asyncio import AsyncEngine

from app.core.constants import ActorType
from app.core.tenancy import TenantContext
from app.db.base import Base
from app.db.session import tenant_session
from tests.integration.conftest import Workspace
from tests.integration.orders_support import QT, SO, line, master, requirement, sent_quotation

TABLES = (
    "requirements",
    "requirement_lines",
    "quotations",
    "quotation_lines",
    "sales_orders",
    "sales_order_lines",
    "purchase_orders",
    "purchase_order_lines",
)


def _ctx(ws: Workspace) -> TenantContext:
    return TenantContext(tenant_id=ws.tenant_id, actor_type=ActorType.SYSTEM)


@pytest.fixture
async def filled(client: httpx.AsyncClient, ws: Workspace) -> Workspace:
    """One row (at least) in every orders table for `ws`."""
    m = await master(client, ws)
    await requirement(client, ws, m.customer)
    q = await sent_quotation(
        client, ws, m.customer, [line(m.acetone, unit_cost="1", supplier_id=m.supplier)]
    )
    so = (await client.post(f"{QT}/{q['id']}/accept", headers=ws.headers())).json()["sales_order"]
    await client.post(
        f"{SO}/{so['id']}/transitions", json={"to": "confirmed"}, headers=ws.headers()
    )
    r = await client.post(f"{SO}/{so['id']}/purchase-orders", headers=ws.headers())
    assert r.status_code == 201, r.text
    return ws


@pytest.mark.parametrize("table", TABLES)
async def test_tenant_sees_only_its_rows(
    filled: Workspace, other_ws: Workspace, table: str
) -> None:
    async with tenant_session(_ctx(filled), filled.sessions) as s:
        mine = (await s.execute(text(f"SELECT count(*) FROM {table}"))).scalar_one()
    async with tenant_session(_ctx(other_ws), other_ws.sessions) as s:
        theirs = (await s.execute(text(f"SELECT count(*) FROM {table}"))).scalar_one()
        updated = (
            await s.execute(text(f"UPDATE {table} SET updated_at = now() RETURNING id"))
        ).all()
        deleted = (await s.execute(text(f"DELETE FROM {table} RETURNING id"))).all()
    assert mine >= 1
    assert theirs == 0
    assert updated == []
    assert deleted == []
    async with tenant_session(_ctx(filled), filled.sessions) as s:
        assert (await s.execute(text(f"SELECT count(*) FROM {table}"))).scalar_one() == mine


@pytest.mark.parametrize("table", TABLES)
async def test_cannot_move_rows_into_another_tenant(filled: Workspace, table: str) -> None:
    with pytest.raises(DBAPIError, match="row-level security"):
        async with tenant_session(_ctx(filled), filled.sessions) as s:
            await s.execute(text(f"UPDATE {table} SET tenant_id = :other"), {"other": uuid.uuid4()})


async def test_cannot_insert_for_another_tenant(filled: Workspace, other_ws: Workspace) -> None:
    with pytest.raises(DBAPIError, match="row-level security"):
        async with tenant_session(_ctx(other_ws), other_ws.sessions) as s:
            await s.execute(
                text(
                    "INSERT INTO requirements (id, tenant_id, ref, status, trade_direction,"
                    " source_channel, received_at, documents_requested, analysis, version)"
                    " VALUES (:id, :t, 'RFQ-X', 'new', 'export', 'manual', now(), '{}', '{}', 1)"
                ),
                {"id": uuid.uuid4(), "t": filled.tenant_id},
            )


@pytest.mark.parametrize("table", TABLES)
async def test_app_role_sees_nothing_without_a_tenant(
    filled: Workspace, app_engine: AsyncEngine, table: str
) -> None:
    async with app_engine.connect() as conn:
        assert (await conn.execute(text(f"SELECT count(*) FROM {table}"))).scalar_one() == 0


def _diff(conn: Connection) -> list[object]:
    ctx = MigrationContext.configure(conn, opts={"compare_type": True})
    tables = set(TABLES)

    def touches_orders(d: object) -> bool:
        items = d if isinstance(d, list) else [d]
        for item in items:
            for part in item if isinstance(item, tuple) else (item,):
                if isinstance(part, str) and part in tables:
                    return True
                name = getattr(part, "name", None)
                table = getattr(getattr(part, "table", None), "name", None)
                if name in tables or table in tables:
                    return True
        return False

    return [d for d in compare_metadata(ctx, Base.metadata) if touches_orders(d)]


async def test_migration_matches_the_models(owner_engine: AsyncEngine) -> None:
    async with owner_engine.connect() as conn:
        assert await conn.run_sync(_diff) == []
