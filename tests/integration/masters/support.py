"""Builders for the masters-ext API tests (ADRs 0130-0132): entities, locations, parties and
orders, all synthetic."""

from __future__ import annotations

import uuid
from typing import Any

import httpx

from app.core.constants import Role
from tests.integration.conftest import Workspace
from tests.integration.orders_support import QT, SO, line, party, product, transition

API = "/api/v1"
ENTITIES = f"{API}/entities"
LOCATIONS = f"{API}/locations"
PARTIES = f"{API}/parties"


async def ok(r: httpx.Response, code: int = 200) -> dict[str, Any]:
    assert r.status_code == code, r.text
    data: dict[str, Any] = r.json()
    return data


def problem(r: httpx.Response, status: int, code: str | None = None) -> dict[str, Any]:
    assert r.status_code == status, r.text
    body: dict[str, Any] = r.json()
    if code is not None:
        assert (body.get("details") or {}).get("code") == code, body
    return body


def with_etag(headers: dict[str, str], version: int) -> dict[str, str]:
    return {**headers, "If-Match": f'W/"{version}"'}


async def default_entity(client: httpx.AsyncClient, ws: Workspace) -> dict[str, Any]:
    rows = (await ok(await client.get(ENTITIES, headers=ws.headers())))["items"]
    return next(e for e in rows if e["is_default"])


async def dubai_entity(
    client: httpx.AsyncClient, ws: Workspace, *, code: str = "DXB", **kw: Any
) -> dict[str, Any]:
    body = {
        "code": code,
        "legal_name": f"Synthetic Trading FZE {uuid.uuid4().hex[:6]}",
        "country": "AE",
        "base_currency": "AED",
        "timezone": "Asia/Dubai",
        **kw,
    }
    return await ok(await client.post(ENTITIES, json=body, headers=ws.headers()), 201)


async def location(
    client: httpx.AsyncClient,
    ws: Workspace,
    *,
    code: str | None = None,
    headers: dict[str, str] | None = None,
    **kw: Any,
) -> dict[str, Any]:
    body = {
        "code": code or f"WH-{uuid.uuid4().hex[:5]}",
        "name": "Synthetic warehouse",
        "kind": "warehouse",
        "line1": "Plot 7, Synthetic Industrial Estate",
        "city": "Vapi",
        "country": "IN",
        **kw,
    }
    return await ok(await client.post(LOCATIONS, json=body, headers=headers or ws.headers()), 201)


async def member_headers(
    client: httpx.AsyncClient, ws: Workspace, role: Role
) -> tuple[dict[str, str], str]:
    """A new member's headers and membership id."""
    headers = await ws.add_member(role)
    me = await ok(await client.get(f"{API}/me", headers=headers))
    rows = await ok(await client.get(f"{API}/workspace/members", headers=ws.headers()))
    member = next(m for m in rows if m["user_id"] == me["user_id"])  # type: ignore[attr-defined]
    return headers, str(member["membership_id"])


async def customer(client: httpx.AsyncClient, ws: Workspace, name: str = "Rhein Buyer") -> str:
    tag = uuid.uuid4().hex[:6]
    return await party(client, ws, f"{name} Synthetic {tag}", ["customer"], default_currency="USD")


async def acetone(client: httpx.AsyncClient, ws: Workspace) -> str:
    return await product(client, ws, f"ACE-{uuid.uuid4().hex[:6]}", "Acetone (synthetic)")


async def sales_order(
    client: httpx.AsyncClient,
    ws: Workspace,
    customer_id: str,
    product_id: str,
    *,
    qty: str = "1000",
    price: str = "1.2500",
    headers: dict[str, str] | None = None,
    **kw: Any,
) -> dict[str, Any]:
    body = {
        "customer_id": customer_id,
        "currency": "USD",
        "incoterm": "FOB",
        "incoterm_place": "Nhava Sheva",
        "lines": [line(product_id, qty, price)],
        **kw,
    }
    return await ok(await client.post(SO, json=body, headers=headers or ws.headers()), 201)


async def pi_issued_order(
    client: httpx.AsyncClient,
    ws: Workspace,
    customer_id: str,
    product_id: str,
    **kw: Any,
) -> dict[str, Any]:
    so = await sales_order(client, ws, customer_id, product_id, **kw)
    return await ok(
        await client.post(f"{SO}/{so['id']}/issue-proforma", json={}, headers=ws.headers())
    )


__all__ = ["QT", "SO", "transition"]
