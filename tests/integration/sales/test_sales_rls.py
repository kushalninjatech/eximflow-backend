"""Row-level security for the C1 sales tables (migration 0051): tenant B can't read, change,
delete or insert tenant A's cost sheets, buyer responses, order versions or line cancellations,
even with direct SQL as the app role; without a tenant nothing is visible. Plus model/migration
parity for the tables 0051 touches."""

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
from tests.integration.orders_support import QT, SO, if_match, line, master, sent_quotation
from tests.integration.sales.support import confirmed_order, ok

TABLES = (
    "quotation_cost_sheets",
    "quotation_responses",
    "quotation_response_lines",
    "sales_order_versions",
    "sales_order_line_cancellations",
)
TOUCHED = (
    *TABLES,
    "requirements",
    "quotations",
    "sales_orders",
    "sales_order_lines",
    "purchase_orders",
    "documents",
    "generated_documents",
    "document_templates",
)


def _ctx(ws: Workspace) -> TenantContext:
    return TenantContext(tenant_id=ws.tenant_id, actor_type=ActorType.SYSTEM)


@pytest.fixture
async def filled(client: httpx.AsyncClient, ws: Workspace) -> Workspace:
    """At least one row in every new table for `ws`."""
    m = await master(client, ws)
    q = await sent_quotation(
        client, ws, m.customer, [line(m.acetone, unit_cost="0.9", supplier_id=m.supplier)]
    )
    sheet = {
        "margin_pct": "10",
        "lines": [{"quotation_line_id": q["lines"][0]["id"], "unit_cost": "0.9"}],
    }
    await ok(await client.put(f"{QT}/{q['id']}/cost-sheet", json=sheet, headers=if_match(ws, 0)))
    answer = {"lines": [{"line_id": q["lines"][0]["id"], "decision": "accepted"}]}
    await ok(await client.post(f"{QT}/{q['id']}/responses", json=answer, headers=ws.headers()), 201)
    so = await confirmed_order(client, ws, m)
    amend = {"reason": "Buyer asked for 1200 kg", "changes": {"notes": "Amended"}}
    so = await ok(
        await client.post(f"{SO}/{so['id']}/amend", json=amend, headers=if_match(ws, so["version"]))
    )
    line_id = so["lines"][0]["id"]
    cancel = {"qty": "100", "reason": "Buyer reduced the order"}
    await ok(
        await client.post(
            f"{SO}/{so['id']}/lines/{line_id}/cancel", json=cancel, headers=ws.headers()
        )
    )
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


async def test_cannot_insert_a_cost_sheet_for_another_tenant(
    filled: Workspace, other_ws: Workspace
) -> None:
    async with tenant_session(_ctx(filled), filled.sessions) as s:
        quotation_id = (await s.execute(text("SELECT id FROM quotations LIMIT 1"))).scalar_one()
    with pytest.raises(DBAPIError, match="row-level security"):
        async with tenant_session(_ctx(other_ws), other_ws.sessions) as s:
            await s.execute(
                text(
                    "INSERT INTO quotation_cost_sheets (id, tenant_id, quotation_id, currency,"
                    " lines, elements, fx_rates, incentives, result, computed_at, version)"
                    " VALUES (:id, :t, :q, 'USD', '[]', '[]', '[]', '[]', '{}', now(), 1)"
                ),
                {"id": uuid.uuid4(), "t": filled.tenant_id, "q": quotation_id},
            )


@pytest.mark.parametrize("table", TABLES)
async def test_app_role_sees_nothing_without_a_tenant(
    filled: Workspace, app_engine: AsyncEngine, table: str
) -> None:
    async with app_engine.connect() as conn:
        assert (await conn.execute(text(f"SELECT count(*) FROM {table}"))).scalar_one() == 0


def _diff(conn: Connection) -> list[object]:
    ctx = MigrationContext.configure(conn, opts={"compare_type": True})
    tables = set(TOUCHED)

    def touches(d: object) -> bool:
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

    return [d for d in compare_metadata(ctx, Base.metadata) if touches(d)]


async def test_migration_matches_the_models(owner_engine: AsyncEngine) -> None:
    async with owner_engine.connect() as conn:
        assert await conn.run_sync(_diff) == []


async def test_new_document_types_are_registered(owner_engine: AsyncEngine) -> None:
    async with owner_engine.connect() as conn:
        rows = (
            await conn.execute(
                text(
                    "SELECT code, we_generate FROM document_types"
                    " WHERE code IN ('QUOTATION', 'SUPPLIER_PO') ORDER BY code"
                )
            )
        ).all()
    assert [tuple(r) for r in rows] == [("QUOTATION", True), ("SUPPLIER_PO", True)]
