"""Builders for the platform-access integration tests: custom roles, members holding them, API
keys and webhook subscriptions (synthetic data only)."""

from __future__ import annotations

import uuid
from typing import Any

import httpx

from app.core.constants import Role
from tests.integration.conftest import Workspace

API = "/api/v1"
ROLES = f"{API}/roles"
MEMBERS = f"{API}/workspace/members"
KEYS = f"{API}/api-keys"
HOOKS = f"{API}/webhook-subscriptions"
DELIVERIES = f"{API}/webhook-deliveries"

SALES_NO_COSTS: dict[str, Any] = {
    "name": "Sales without costs",
    "description": "Sells; never sees what we pay, our margin or who supplies us.",
    "permissions": [
        "tenant:read",
        "master:read",
        "master:write",
        "trade:read",
        "trade:write",
        "documents:write",
    ],
    "hidden_fields": [
        {"field_class": "cost"},
        {"field_class": "margin"},
        {"field_class": "supplier"},
    ],
}


async def ok(r: httpx.Response, code: int = 200) -> Any:
    assert r.status_code == code, r.text
    return r.json()


def problem(r: httpx.Response, status: int, code: str | None = None) -> dict[str, Any]:
    assert r.status_code == status, r.text
    body: dict[str, Any] = r.json()
    if code is not None:
        assert (body.get("details") or {}).get("code") == code, body
    return body


def subject_of(headers: dict[str, str]) -> str:
    return headers["Authorization"].rsplit(":", 1)[1]


async def member_id(client: httpx.AsyncClient, ws: Workspace, headers: dict[str, str]) -> str:
    """The membership id behind a member's headers (the owner's too)."""
    members = await ok(await client.get(MEMBERS, headers=ws.headers()))
    if subject_of(headers) == ws.owner_subject:
        return str(next(m["membership_id"] for m in members if m["user_id"] == str(ws.owner_id)))
    email = f"{subject_of(headers)}@example.test"
    return str(next(m["membership_id"] for m in members if m["email"] == email))


async def create_role(
    client: httpx.AsyncClient,
    ws: Workspace,
    body: dict[str, Any] | None = None,
    *,
    headers: dict[str, str] | None = None,
    **changes: Any,
) -> dict[str, Any]:
    payload = {**(body or SALES_NO_COSTS), **changes}
    if "name" not in changes:
        payload["name"] = f"{payload['name']} {uuid.uuid4().hex[:6]}"
    data: dict[str, Any] = await ok(
        await client.post(ROLES, json=payload, headers=headers or ws.headers()), 201
    )
    return data


async def assign(
    client: httpx.AsyncClient,
    ws: Workspace,
    member: str,
    role_id: str | None,
    *,
    headers: dict[str, str] | None = None,
) -> httpx.Response:
    return await client.patch(
        f"{MEMBERS}/{member}", json={"custom_role_id": role_id}, headers=headers or ws.headers()
    )


async def member_with_role(
    client: httpx.AsyncClient,
    ws: Workspace,
    role: dict[str, Any],
    *,
    base: Role = Role.SALES,
) -> dict[str, str]:
    """A new member on `base` who then gets the custom role; returns their headers."""
    headers = await ws.add_member(base)
    r = await assign(client, ws, await member_id(client, ws, headers), str(role["id"]))
    assert r.status_code == 200, r.text
    return headers


async def create_key(
    client: httpx.AsyncClient,
    ws: Workspace,
    scopes: list[str],
    *,
    headers: dict[str, str] | None = None,
    **extra: Any,
) -> dict[str, Any]:
    data: dict[str, Any] = await ok(
        await client.post(
            KEYS,
            json={"name": f"ERP sync {uuid.uuid4().hex[:4]}", "scopes": scopes, **extra},
            headers=headers or ws.headers(),
        ),
        201,
    )
    return data


def bearer(token: str) -> dict[str, str]:
    return {"Authorization": f"Bearer {token}"}


async def customer(client: httpx.AsyncClient, ws: Workspace) -> str:
    body = {
        "legal_name": f"Rhein Chemie Synthetic {uuid.uuid4().hex[:6]}",
        "roles": ["customer"],
        "country": "DE",
    }
    return str(
        (await ok(await client.post(f"{API}/parties", json=body, headers=ws.headers()), 201))["id"]
    )


def shipment_body(customer_id: str, **overrides: Any) -> dict[str, Any]:
    return {
        "customer_id": customer_id,
        "destination_country": "DE",
        "origin_country": "IN",
        "pol": "INNSA",
        "pod": "DEHAM",
        "incoterm": "CIF",
        "incoterm_place": "Hamburg",
        "payment_method": "lc_sight",
        **overrides,
    }


async def new_shipment(
    client: httpx.AsyncClient, ws: Workspace, headers: dict[str, str] | None = None
) -> dict[str, Any]:
    body = shipment_body(await customer(client, ws))
    data: dict[str, Any] = await ok(
        await client.post(f"{API}/shipments", json=body, headers=headers or ws.headers()), 201
    )
    return data
