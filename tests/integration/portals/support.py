"""Builders for the outside-people tests (ADR 0410): parties in each role, shipments that name
them, a purchase order to a supplier, and the request body of an invitation."""

from __future__ import annotations

import uuid
from dataclasses import dataclass
from typing import Any

import httpx
from sqlalchemy import select

from app.core.access_constants import AuthOutboxKind
from app.core.constants import ActorType
from app.core.tenancy import TenantContext
from app.db.session import tenant_session
from app.models.outbox import OutboxItem
from tests.integration.conftest import Workspace
from tests.integration.orders_support import PO, party, product

URL = "/api/v1/workspace/external-users"
EXTERNAL_KINDS = (AuthOutboxKind.EXTERNAL_INVITE.value, AuthOutboxKind.EXTERNAL_REVOKE.value)
MEMBER_KINDS = (
    AuthOutboxKind.INVITE.value,
    AuthOutboxKind.REVOKE.value,
    AuthOutboxKind.REMOVE_MEMBER.value,
)


@dataclass(frozen=True)
class Cast:
    """One workspace's synthetic counterparties."""

    cha: str
    forwarder: str
    buyer: str
    supplier: str
    other_cha: str


async def cast(client: httpx.AsyncClient, ws: Workspace) -> Cast:
    tag = uuid.uuid4().hex[:6]
    return Cast(
        cha=await party(
            client, ws, f"Harbourline CHA Synthetic {tag}", ["customs_broker"], country="IN"
        ),
        forwarder=await party(
            client, ws, f"Bluewake Forwarding Synthetic {tag}", ["freight_forwarder"]
        ),
        buyer=await party(client, ws, f"Rhein Chemie Synthetic {tag}", ["customer"]),
        supplier=await party(
            client, ws, f"Gujarat Solvents Synthetic {tag}", ["supplier"], country="IN"
        ),
        other_cha=await party(
            client, ws, f"Quayside CHA Synthetic {tag}", ["customs_broker"], country="IN"
        ),
    )


async def shipment(client: httpx.AsyncClient, ws: Workspace, customer: str, **kw: Any) -> str:
    body: dict[str, Any] = {
        "customer_id": customer,
        "destination_country": "DE",
        "origin_country": "IN",
        "pol": "INNSA",
        "pod": "DEHAM",
        "incoterm": "CIF",
        "incoterm_place": "Hamburg",
        "payment_method": "lc_sight",
        **kw,
    }
    r = await client.post("/api/v1/shipments", json=body, headers=ws.headers())
    assert r.status_code == 201, r.text
    return str(r.json()["id"])


async def purchase_order(client: httpx.AsyncClient, ws: Workspace, supplier: str) -> str:
    acetone = await product(client, ws, f"ACE-{uuid.uuid4().hex[:6]}", "Acetone 99.5% (synthetic)")
    body = {
        "supplier_id": supplier,
        "currency": "USD",
        "lines": [
            {
                "product_id": acetone,
                "description": "Acetone",
                "quantity": "10",
                "unit": "KGM",
                "unit_price": "1",
            }
        ],
    }
    r = await client.post(PO, json=body, headers=ws.headers())
    assert r.status_code == 201, r.text
    return str(r.json()["id"])


def invite_body(party_id: str, kind: str = "cha", **kw: Any) -> dict[str, Any]:
    body: dict[str, Any] = {
        "email": f"ops-{uuid.uuid4().hex[:8]}@harbourline-cha.example",
        "name": "Ravi Synthetic",
        "kind": kind,
        "party_id": party_id,
        "access": {"mode": "all_for_party", "shipment_ids": [], "purchase_order_ids": []},
        "language": "en",
    }
    body.update(kw)
    return body


def selected(shipments: list[str] | None = None, orders: list[str] | None = None) -> dict[str, Any]:
    return {
        "mode": "selected",
        "shipment_ids": shipments or [],
        "purchase_order_ids": orders or [],
    }


def match(version: int) -> dict[str, str]:
    return {"If-Match": f'W/"{version}"'}


def system_ctx(ws: Workspace) -> TenantContext:
    return TenantContext(tenant_id=ws.tenant_id, actor_type=ActorType.SYSTEM)


async def auth_items(ws: Workspace, subject_id: str | None = None) -> list[OutboxItem]:
    """The workspace's auth outbox items (external and member), oldest first."""
    async with tenant_session(system_ctx(ws), ws.sessions) as s:
        stmt = select(OutboxItem).where(OutboxItem.kind.in_([*EXTERNAL_KINDS, *MEMBER_KINDS]))
        if subject_id is not None:
            stmt = stmt.where(OutboxItem.subject_id == uuid.UUID(subject_id))
        return list(
            (await s.execute(stmt.order_by(OutboxItem.created_at, OutboxItem.id))).scalars()
        )
