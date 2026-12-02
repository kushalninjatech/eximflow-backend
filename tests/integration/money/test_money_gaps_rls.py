"""Row-level security for the tables migration 0062 adds (ADR 0006): another workspace can't read,
change, delete or move these rows, even with SQL as the app role; nothing is visible without a
tenant. Plus the subject CHECKs accept `outgoing_payment` and the new invoice columns hold their
rules."""

from __future__ import annotations

import uuid
from collections.abc import Iterator

import httpx
import pytest
from sqlalchemy import text
from sqlalchemy.exc import DBAPIError
from sqlalchemy.ext.asyncio import AsyncEngine

from app.core import clock
from app.db.session import tenant_session
from tests.integration.conftest import Workspace
from tests.integration.money.support import outgoing, receipt_as_advance, supplier
from tests.integration.payments.money_support import ctx
from tests.integration.payments.support import NOW, customer, invoice, sales_order

TABLES = ("order_advances", "outgoing_payments")


@pytest.fixture(autouse=True)
def frozen() -> Iterator[None]:
    with clock.frozen_at(NOW):
        yield


@pytest.fixture
async def filled(client: httpx.AsyncClient, ws: Workspace) -> Workspace:
    cust = await customer(client, ws)
    so = await sales_order(client, ws, cust)
    await invoice(client, ws, so["id"], amount="100.00")
    await receipt_as_advance(client, ws, so["id"], "100.00")
    await outgoing(client, ws, await supplier(client, ws), "50.00")
    return ws


@pytest.mark.parametrize("table", TABLES)
async def test_tenant_sees_only_its_rows(
    filled: Workspace, other_ws: Workspace, table: str
) -> None:
    async with tenant_session(ctx(filled), filled.sessions) as s:
        mine = (await s.execute(text(f"SELECT count(*) FROM {table}"))).scalar_one()
    async with tenant_session(ctx(other_ws), other_ws.sessions) as s:
        theirs = (await s.execute(text(f"SELECT count(*) FROM {table}"))).scalar_one()
        updated = (
            await s.execute(text(f"UPDATE {table} SET updated_at = now() RETURNING id"))
        ).all()
        deleted = (await s.execute(text(f"DELETE FROM {table} RETURNING id"))).all()
    assert mine >= 1
    assert (theirs, updated, deleted) == (0, [], [])
    async with tenant_session(ctx(filled), filled.sessions) as s:
        assert (await s.execute(text(f"SELECT count(*) FROM {table}"))).scalar_one() == mine


@pytest.mark.parametrize("table", TABLES)
async def test_cannot_move_rows_into_another_tenant(filled: Workspace, table: str) -> None:
    with pytest.raises(DBAPIError, match="row-level security"):
        async with tenant_session(ctx(filled), filled.sessions) as s:
            await s.execute(text(f"UPDATE {table} SET tenant_id = :other"), {"other": uuid.uuid4()})


async def test_cannot_insert_for_another_tenant(filled: Workspace, other_ws: Workspace) -> None:
    async with tenant_session(ctx(filled), filled.sessions) as s:
        row = (
            await s.execute(text("SELECT payee_party_id, ref FROM outgoing_payments LIMIT 1"))
        ).one()
    with pytest.raises(DBAPIError, match="row-level security"):
        async with tenant_session(ctx(other_ws), other_ws.sessions) as s:
            await s.execute(
                text(
                    "INSERT INTO outgoing_payments (id, tenant_id, ref, kind, status,"
                    " payee_party_id, amount, currency, payment_date, method, version)"
                    " VALUES (:id, :t, 'OP-X', 'payment', 'drafted', :payee, 1, 'USD',"
                    " '2026-11-01', 'other', 1)"
                ),
                {"id": uuid.uuid4(), "t": filled.tenant_id, "payee": row[0]},
            )


@pytest.mark.parametrize("table", TABLES)
async def test_app_role_sees_nothing_without_a_tenant(
    filled: Workspace, app_engine: AsyncEngine, table: str
) -> None:
    async with app_engine.connect() as conn:
        assert (await conn.execute(text(f"SELECT count(*) FROM {table}"))).scalar_one() == 0


async def test_an_advance_balance_and_status_must_agree(filled: Workspace) -> None:
    with pytest.raises(DBAPIError, match="status_matches_balance"):
        async with tenant_session(ctx(filled), filled.sessions) as s:
            await s.execute(text("UPDATE order_advances SET status = 'applied'"))
    with pytest.raises(DBAPIError, match="applied_range"):
        async with tenant_session(ctx(filled), filled.sessions) as s:
            await s.execute(text("UPDATE order_advances SET applied_amount = amount + 1"))


async def test_a_booked_rate_needs_its_date_and_base(filled: Workspace) -> None:
    with pytest.raises(DBAPIError, match="booked_rate_complete"):
        async with tenant_session(ctx(filled), filled.sessions) as s:
            await s.execute(text("UPDATE invoices SET booked_fx_rate = 83"))
