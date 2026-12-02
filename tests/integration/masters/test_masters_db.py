"""Database rules of masters-ext (migration 0070, ADRs 0130-0132): row-level security on every
new table, the entity trigger (parent → chosen entity → default, created on demand), the
location trigger for writers that skip the service, and the ORM entity filter."""

from __future__ import annotations

import uuid
from typing import Any

import httpx
import pytest
from sqlalchemy import select, text
from sqlalchemy.exc import DBAPIError, IntegrityError

from app.core import clock
from app.core.constants import ActorType, Role
from app.core.tenancy import TenantContext
from app.db.entities import EntityForbiddenError
from app.db.session import tenant_session
from app.models.orders import PurchaseOrder, Requirement, SalesOrder
from app.repositories.entity import LegalEntityRepository
from tests.integration.conftest import Workspace, WorkspaceFactory
from tests.integration.masters.support import (
    API,
    PARTIES,
    SO,
    acetone,
    customer,
    default_entity,
    dubai_entity,
    location,
    ok,
    sales_order,
    transition,
)

NEW_TABLES = (
    "legal_entities",
    "locations",
    "membership_entities",
    "intercompany_links",
    "party_credit_limits",
    "sales_order_credit_holds",
    "party_kyc_documents",
    "party_merges",
)


def _ctx(ws: Workspace, **kw: Any) -> TenantContext:
    return TenantContext(tenant_id=ws.tenant_id, actor_type=ActorType.SYSTEM, **kw)


async def _count(ws: Workspace, table: str) -> int:
    async with tenant_session(_ctx(ws), ws.sessions) as s:
        return int((await s.execute(text(f"SELECT count(*) FROM {table}"))).scalar_one())


async def _fill(client: httpx.AsyncClient, ws: Workspace) -> None:
    """One row in every new table, through the API."""
    h = ws.headers()
    india = await default_entity(client, ws)
    supplier = await ok(
        await client.post(
            PARTIES,
            json={"legal_name": "Synthetic India", "roles": ["supplier"], "country": "IN"},
            headers=h,
        ),
        201,
    )
    await ok(
        await client.patch(
            f"{API}/entities/{india['id']}",
            json={"party_id": supplier["id"]},
            headers={**h, "If-Match": f'W/"{india["version"]}"'},
        )
    )
    dxb = await dubai_entity(client, ws)
    await location(client, ws)
    sales = await ws.add_member(Role.SALES)
    me = await ok(await client.get(f"{API}/me", headers=sales))
    members = await ok(await client.get(f"{API}/workspace/members", headers=h))
    member = next(m for m in members if m["user_id"] == me["user_id"])  # type: ignore[attr-defined]
    await ok(
        await client.put(
            f"{API}/workspace/members/{member['membership_id']}/entities",
            json={"entity_ids": [dxb["id"]]},
            headers=h,
        )
    )
    acet = await acetone(client, ws)
    so = await sales_order(client, ws, dxb["party_id"], acet)
    await ok(await transition(client, ws, f"{SO}/{so['id']}", "confirmed"))
    await ok(
        await client.post(f"{SO}/{so['id']}/intercompany-purchase-order", json={}, headers=h), 201
    )
    buyer = await customer(client, ws)
    await ok(
        await client.post(
            f"{PARTIES}/{buyer}/credit-limits", json={"amount": "1", "currency": "INR"}, headers=h
        ),
        201,
    )
    held = await sales_order(client, ws, buyer, acet)
    assert (await transition(client, ws, f"{SO}/{held['id']}", "confirmed")).status_code == 202
    await ok(
        await client.post(f"{PARTIES}/{buyer}/kyc-documents", json={"kind": "other"}, headers=h),
        201,
    )
    dup = await customer(client, ws, "Duplicate")
    await ok(await client.post(f"{PARTIES}/{dup}/merge", json={"into_party_id": buyer}, headers=h))


async def test_every_new_table_is_tenant_isolated(
    client: httpx.AsyncClient, ws: Workspace, other_ws: Workspace
) -> None:
    await _fill(client, ws)
    for table in NEW_TABLES:
        assert await _count(ws, table) >= 1, table
        theirs = 1 if table == "legal_entities" else 0  # the other workspace's own default
        assert await _count(other_ws, table) == theirs, table


@pytest.mark.parametrize("table", NEW_TABLES)
async def test_rows_cannot_be_moved_into_another_workspace(
    client: httpx.AsyncClient, ws: Workspace, other_ws: Workspace, table: str
) -> None:
    await _fill(client, ws)
    with pytest.raises(DBAPIError):
        async with tenant_session(_ctx(ws), ws.sessions) as s:
            await s.execute(text(f"UPDATE {table} SET tenant_id = :t"), {"t": other_ws.tenant_id})


async def test_the_default_entity_is_created_on_demand(make_workspace: WorkspaceFactory) -> None:
    ws = await make_workspace(country="AE", currency="AED")
    async with tenant_session(_ctx(ws), ws.sessions) as s:
        await s.execute(text("DELETE FROM legal_entities"))
    async with tenant_session(_ctx(ws), ws.sessions) as s:
        requirement = Requirement(
            tenant_id=ws.tenant_id,
            ref=f"RFQ-{uuid.uuid4().hex[:6]}",
            status="new",
            received_at=clock.now(),
        )
        s.add(requirement)
        await s.flush()
        entity_id = requirement.entity_id
        entity = await LegalEntityRepository(s).default()
    assert entity.id == entity_id
    assert (entity.code, entity.country, entity.base_currency) == ("AE", "AE", "AED")


async def test_the_chosen_entity_and_parents_fill_entity_id(
    client: httpx.AsyncClient, ws: Workspace
) -> None:
    dxb = await dubai_entity(client, ws)
    india = await default_entity(client, ws)
    so = await sales_order(client, ws, await customer(client, ws), await acetone(client, ws))
    chosen = uuid.UUID(dxb["id"])
    async with tenant_session(_ctx(ws, entity_id=chosen), ws.sessions) as s:
        parent = (
            await s.execute(select(SalesOrder).where(SalesOrder.id == uuid.UUID(so["id"])))
        ).scalar_one()
        loose = _purchase(ws, parent, sales_order_id=None)
        child = _purchase(ws, parent, sales_order_id=parent.id)
        s.add_all([loose, child])
        await s.flush()
        assert loose.entity_id == chosen
        # The parent's entity wins over the chosen one.
        assert str(child.entity_id) == india["id"]


def _purchase(ws: Workspace, so: SalesOrder, *, sales_order_id: uuid.UUID | None) -> PurchaseOrder:
    return PurchaseOrder(
        tenant_id=ws.tenant_id,
        ref=f"PO-{uuid.uuid4().hex[:8]}",
        status="draft",
        supplier_id=so.customer_id,
        sales_order_id=sales_order_id,
        trade_direction="export",
        currency="USD",
        order_date=so.created_at.date(),
    )


async def test_the_location_trigger_backs_up_the_service(
    client: httpx.AsyncClient, ws: Workspace
) -> None:
    dxb = await dubai_entity(client, ws)
    dubai_wh = await location(client, ws, country="AE", city="Dubai", entity_id=dxb["id"])
    so = await sales_order(client, ws, await customer(client, ws), await acetone(client, ws))
    with pytest.raises(IntegrityError):
        async with tenant_session(_ctx(ws), ws.sessions) as s:
            await s.execute(
                text("UPDATE sales_orders SET ship_from_location_id = :loc WHERE id = :so"),
                {"loc": dubai_wh["id"], "so": so["id"]},
            )


async def test_the_orm_filter_limits_reads_and_writes_of_restricted_sessions(
    client: httpx.AsyncClient, ws: Workspace
) -> None:
    dxb = await dubai_entity(client, ws)
    acet = await acetone(client, ws)
    buyer = await customer(client, ws)
    india_so = await sales_order(client, ws, buyer, acet)
    dubai_so = await sales_order(client, ws, buyer, acet, entity_id=dxb["id"])
    scope = frozenset({uuid.UUID(dxb["id"])})
    async with tenant_session(
        _ctx(ws, entity_scope=scope, entity_id=uuid.UUID(dxb["id"])), ws.sessions
    ) as s:
        ids = {str(i) for i in (await s.execute(select(SalesOrder.id))).scalars()}
        assert dubai_so["id"] in ids
        assert india_so["id"] not in ids
        assert await s.get(SalesOrder, uuid.UUID(india_so["id"])) is None
        # Opting out for an aggregate sees every entity.
        everything = (
            await s.execute(select(SalesOrder.id).execution_options(entity_scope=False))
        ).scalars()
        assert india_so["id"] in {str(i) for i in everything}
    with pytest.raises(EntityForbiddenError):
        await _insert_sales_order(ws, scope, uuid.UUID(buyer))


async def _insert_sales_order(
    ws: Workspace, scope: frozenset[uuid.UUID], customer_id: uuid.UUID
) -> None:
    """A restricted session inserting an order: it lands in the default entity (outside)."""
    async with tenant_session(_ctx(ws, entity_scope=scope), ws.sessions) as s:
        s.add(
            SalesOrder(
                tenant_id=ws.tenant_id,
                ref=f"SO-FORBIDDEN-{uuid.uuid4().hex[:4]}",
                status="draft",
                customer_id=customer_id,
                trade_direction="export",
                currency="USD",
            )
        )
        await s.flush()
