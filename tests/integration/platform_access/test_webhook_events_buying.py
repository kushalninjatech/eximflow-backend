"""Buying-side outbound webhook events (ADR 0147 amendment): a domain event writes one delivery
with only allow-listed fields; supplier-side events follow the subscription role; isolation."""

from __future__ import annotations

import uuid
from typing import Any

import httpx
import pytest

from app.core.constants import ActorType
from app.core.tenancy import TenantContext
from app.db.session import tenant_session
from app.models.audit import DomainEvent
from app.repositories.event_hooks import HookScope
from app.services.webhooks.fanout import fan_out
from tests.integration.buying.support import masters
from tests.integration.conftest import Workspace
from tests.integration.money.support import outgoing
from tests.integration.platform_access.support import (
    API,
    DELIVERIES,
    HOOKS,
    create_role,
    ok,
    problem,
)

URL = "https://hooks.example.com/eximflow"
LEAK = {"unit_cost": "9.00", "total_amount": "100.00", "margin_pct": "12", "label": "x"}


async def subscribe(
    client: httpx.AsyncClient, ws: Workspace, events: list[str], role: str = "admin"
) -> dict[str, Any]:
    body = {"url": URL, "event_types": events, "role": role}
    data: dict[str, Any] = await ok(await client.post(HOOKS, json=body, headers=ws.headers()), 201)
    return data


async def deliveries(client: httpx.AsyncClient, ws: Workspace, sub_id: str) -> list[dict[str, Any]]:
    page = await ok(await client.get(f"{HOOKS}/{sub_id}/deliveries", headers=ws.headers()))
    items: list[dict[str, Any]] = page["items"]
    return items


async def fire(ws: Workspace, type_: str, subject_id: uuid.UUID, payload: dict[str, Any]) -> int:
    ctx = TenantContext(tenant_id=ws.tenant_id, actor_type=ActorType.SYSTEM)
    event = DomainEvent(
        id=uuid.uuid4(),
        tenant_id=ws.tenant_id,
        type=type_,
        subject_type="x",
        subject_id=subject_id,
        actor_type="system",
        payload=payload,
    )
    async with tenant_session(ctx, ws.sessions) as s:
        return await fan_out(HookScope(s), ctx, event)


async def data_of(client: httpx.AsyncClient, ws: Workspace, sub_id: str) -> dict[str, Any]:
    [d] = await deliveries(client, ws, sub_id)
    detail = await ok(await client.get(f"{DELIVERIES}/{d['id']}", headers=ws.headers()))
    assert detail["payload"]["type"] == d["event_type"]
    body: dict[str, Any] = detail["payload"]["data"]
    return body


CASES: list[tuple[str, str, str, dict[str, Any], dict[str, Any]]] = [
    (
        "vendor_bill.created",
        "vendor_bill.created",
        "/vendor-bills/{id}",
        {"ref": "VB-1", "purchase_order_id": "p", "kind": "po", "match_status": "matched", **LEAK},
        {"ref": "VB-1", "purchase_order_id": "p", "kind": "po", "match_status": "matched"},
    ),
    (
        "vendor_bill.matched",
        "vendor_bill.matched",
        "/vendor-bills/{id}",
        {"ref": "VB-1", "from": "pending", "to": "matched", **LEAK},
        {"ref": "VB-1", "from": "pending", "to": "matched"},
    ),
    (
        "payment_out.created",
        "outgoing_payment.drafted",
        "/outgoing-payments/{id}",
        {"ref": "OP-1", "status": "draft", **LEAK},
        {"ref": "OP-1", "status": "draft"},
    ),
    (
        "lot.allocated",
        "lot.allocated",
        "/lots/{id}",
        {"ref": "L-1", "quantity": "5", "unit": "KG", "target_ref": "SO-1", **LEAK},
        {"ref": "L-1", "quantity": "5", "unit": "KG", "target_ref": "SO-1"},
    ),
    (
        "lot.allocation_released",
        "lot.allocation_released",
        "/lots/{id}",
        {"ref": "L-1", "quantity": "5", "unit": "KG", "reason": "cancelled", **LEAK},
        {"ref": "L-1", "quantity": "5", "unit": "KG", "reason": "cancelled"},
    ),
    (
        "sample.dispatched",
        "sample.dispatched",
        "/samples/{id}",
        {"courier": "DHL", "tracking_number": "T1", **LEAK},
        {"courier": "DHL", "tracking_number": "T1"},
    ),
]


@pytest.mark.parametrize(("key", "source", "path", "payload", "expected"), CASES)
async def test_a_domain_event_writes_one_allow_listed_delivery(
    client: httpx.AsyncClient,
    ws: Workspace,
    key: str,
    source: str,
    path: str,
    payload: dict[str, Any],
    expected: dict[str, Any],
) -> None:
    sub = await subscribe(client, ws, [key])
    subject = uuid.uuid4()
    assert await fire(ws, source, subject, payload) == 1
    data = await data_of(client, ws, sub["id"])
    assert data.pop("object") == {
        "type": key.split(".")[0] if key != "payment_out.created" else "outgoing_payment",
        "id": str(subject),
        "url": f"{API}{path.format(id=subject)}",
    }
    assert data == expected


async def test_advance_events_link_the_advance(client: httpx.AsyncClient, ws: Workspace) -> None:
    sub = await subscribe(client, ws, ["advance.applied", "advance.released"])
    receipt, advance = uuid.uuid4(), uuid.uuid4()
    body = {"advance_id": str(advance), "invoices": ["INV-1"], **LEAK}
    assert await fire(ws, "advance.applied", receipt, body) == 1
    assert await fire(ws, "advance.released", receipt, {"advance_id": str(advance)}) == 1
    items = await deliveries(client, ws, sub["id"])
    assert {i["event_type"] for i in items} == {"advance.applied", "advance.released"}
    for item in items:
        detail = await ok(await client.get(f"{DELIVERIES}/{item['id']}", headers=ws.headers()))
        data = detail["payload"]["data"]
        assert data["object"]["id"] == str(advance)
        assert data["object"]["url"] == f"{API}/advances/{advance}"
        assert not set(LEAK) & set(data)


async def test_a_payment_out_created_through_the_api_is_delivered(
    client: httpx.AsyncClient, ws: Workspace
) -> None:
    m = await masters(client, ws)
    sub = await subscribe(client, ws, ["payment_out.created"])
    payment = await outgoing(client, ws, m.supplier, "500.00")
    data = await data_of(client, ws, sub["id"])
    assert data["object"]["id"] == payment["id"]
    assert data["object"]["url"] == f"{API}/outgoing-payments/{payment['id']}"
    assert data["ref"] == payment["ref"]
    assert "amount" not in data


async def test_supplier_side_events_are_closed_to_roles_that_cannot_see_costs(
    client: httpx.AsyncClient, ws: Workspace
) -> None:
    hiding = await create_role(
        client,
        ws,
        {
            "name": "Buyer no suppliers",
            "permissions": ["tenant:read", "trade:read", "finance:read"],
            "hidden_fields": [{"field_class": "supplier"}],
        },
    )
    for key in ("vendor_bill.created", "vendor_bill.matched", "payment_out.created"):
        for role in ({"role": "viewer"}, {"custom_role_id": hiding["id"]}):
            r = await client.post(
                HOOKS,
                json={"url": URL, "event_types": [key], **role},
                headers=ws.headers(),
            )
            problem(r, 422, "event_not_readable")
    seeing = await subscribe(client, ws, ["vendor_bill.created", "payment_out.created"], "finance")
    blind = await subscribe(client, ws, ["lot.allocated"], "viewer")
    subject = uuid.uuid4()
    assert await fire(ws, "vendor_bill.created", subject, {"ref": "VB-1"}) == 1
    assert await fire(ws, "lot.allocated", subject, {"ref": "L-1"}) == 1
    [got] = await deliveries(client, ws, seeing["id"])
    assert got["event_type"] == "vendor_bill.created"
    assert len(await deliveries(client, ws, blind["id"])) == 1


async def test_another_workspaces_subscription_never_receives_them(
    client: httpx.AsyncClient, ws: Workspace, other_ws: Workspace
) -> None:
    mine = await subscribe(client, ws, ["lot.allocated", "vendor_bill.created"])
    theirs = await subscribe(client, other_ws, ["lot.allocated", "vendor_bill.created"])
    assert await fire(ws, "lot.allocated", uuid.uuid4(), {"ref": "L-1"}) == 1
    assert await fire(ws, "vendor_bill.created", uuid.uuid4(), {"ref": "VB-1"}) == 1
    assert len(await deliveries(client, ws, mine["id"])) == 2
    assert await deliveries(client, other_ws, theirs["id"]) == []


async def test_the_event_list_names_them(client: httpx.AsyncClient, ws: Workspace) -> None:
    listed = await ok(await client.get(f"{API}/webhook-events", headers=ws.headers()))
    keys = {e["key"] for e in listed}
    assert keys >= {c[0] for c in CASES} | {"advance.applied", "advance.released"}
