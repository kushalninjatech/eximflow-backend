"""A sales order lists the rules in force on its latest ship date, else today in the workspace's
zone (#732)."""

from __future__ import annotations

from datetime import UTC, date, datetime
from typing import Any

import httpx
import pytest
from sqlalchemy import text, update

from app.core import clock
from app.core.constants import ActorType
from app.core.tenancy import TenantContext
from app.db.session import tenant_session
from app.models.tenant import Tenant
from tests.integration.conftest import Workspace
from tests.integration.orders_support import (
    QT,
    SO,
    Master,
    create_quotation,
    line,
    master,
    transition,
)
from tests.integration.sales.support import ok


async def cn_food_order(
    client: httpx.AsyncClient, ws: Workspace, latest_ship_date: date | None
) -> dict[str, Any]:
    """A confirmed export order to a CN customer, one food line."""
    m: Master = await master(client, ws)
    customer = await client.post(
        "/api/v1/parties",
        json={"legal_name": "Shanghai Foods Synthetic", "roles": ["customer"], "country": "CN"},
        headers=ws.headers(),
    )
    assert customer.status_code == 201, customer.text
    food = await client.post(
        "/api/v1/products",
        json={
            "sku": "FOOD-732",
            "name": "Cumin seeds (synthetic)",
            "category": "chemicals",
            "unit": "KGM",
            "attributes": {"flags": ["food"]},
        },
        headers=ws.headers(),
    )
    assert food.status_code == 201, food.text
    q = await create_quotation(
        client,
        ws,
        customer.json()["id"],
        [line(food.json()["id"], "1000", "1.2500", unit_cost="0.9800", supplier_id=m.supplier)],
    )
    await ok(await transition(client, ws, f"{QT}/{q['id']}", "sent"))
    accepted = await ok(
        await client.post(
            f"{QT}/{q['id']}/accept", json={"payment_method": "advance"}, headers=ws.headers()
        ),
        201,
    )
    so = await ok(
        await transition(client, ws, f"{SO}/{accepted['sales_order']['id']}", "confirmed")
    )
    ctx = TenantContext(tenant_id=ws.tenant_id, actor_type=ActorType.SYSTEM)
    async with tenant_session(ctx, ws.sessions) as s:
        await s.execute(
            text("UPDATE sales_orders SET latest_ship_date = :d WHERE id = :id"),
            {"d": latest_ship_date, "id": so["id"]},
        )
    return so


def gacc_reasons(body: dict[str, Any]) -> list[str]:
    [row] = [d for d in body["documents"] if d["document_type_code"] == "REG_GACC_FOOD"]
    return [r["rule_key"] for r in row["reasons"]]


@pytest.mark.parametrize(
    ("day", "rule"),
    [(date(2026, 5, 15), "cn.dest.gacc_248"), (date(2026, 7, 1), "cn.dest.gacc_280")],
)
async def test_ac1_order_uses_its_latest_ship_date(
    client: httpx.AsyncClient, ws: Workspace, day: date, rule: str
) -> None:
    so = await cn_food_order(client, ws, day)
    body = await ok(await client.get(f"{SO}/{so['id']}/requirements", headers=ws.headers()))
    assert body["facts"]["destination_country"] == "CN"
    assert body["facts"]["on_date"] == day.isoformat()
    assert gacc_reasons(body) == [rule]


@pytest.mark.parametrize(
    ("zone", "day", "rule"),
    [
        ("UTC", "2026-05-31", "cn.dest.gacc_248"),
        ("Asia/Kolkata", "2026-06-01", "cn.dest.gacc_280"),
    ],
)
async def test_ac2_order_without_a_date_uses_today_in_the_workspace_zone(
    client: httpx.AsyncClient, ws: Workspace, zone: str, day: str, rule: str
) -> None:
    so = await cn_food_order(client, ws, None)
    ctx = TenantContext(tenant_id=ws.tenant_id, actor_type=ActorType.SYSTEM)
    async with tenant_session(ctx, ws.sessions) as s:
        await s.execute(update(Tenant).where(Tenant.id == ws.tenant_id).values(timezone=zone))
    with clock.frozen_at(datetime(2026, 5, 31, 20, 0, tzinfo=UTC)):
        body = await ok(await client.get(f"{SO}/{so['id']}/requirements", headers=ws.headers()))
    assert body["facts"]["on_date"] == day
    assert gacc_reasons(body) == [rule]
