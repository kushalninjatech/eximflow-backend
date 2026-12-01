"""Builders for the product-quality API tests (synthetic data only)."""

from __future__ import annotations

import uuid
from typing import Any

import httpx

from app.core.constants import ActorType
from app.core.tenancy import TenantContext
from tests.integration.conftest import Workspace

API = "/api/v1"
PRODUCTS = f"{API}/products"
INSPECTIONS = f"{API}/inspections"
PO = f"{API}/orders/purchase-orders"


def match(version: int | str) -> dict[str, str]:
    return {"If-Match": f'W/"{version}"'}


def ok(r: httpx.Response, status: int = 200) -> dict[str, Any]:
    assert r.status_code == status, r.text
    if status == 204:
        return {}
    data: dict[str, Any] = r.json()
    return data


def code(r: httpx.Response) -> str | None:
    details = r.json().get("details") or {}
    return details.get("code") if isinstance(details, dict) else None


def sys_ctx(ws: Workspace) -> TenantContext:
    return TenantContext(tenant_id=ws.tenant_id, actor_type=ActorType.SYSTEM)


async def product(client: httpx.AsyncClient, ws: Workspace, **kw: Any) -> dict[str, Any]:
    body: dict[str, Any] = {
        "sku": f"ACE-{uuid.uuid4().hex[:6]}",
        "name": "Acetone 99.5% (synthetic)",
        "category": "chemicals",
        "unit": "KGM",
        "hs_code": "29141100",
        "grade": "Technical",
        "cas_number": "67-64-1",
        **kw,
    }
    return ok(await client.post(PRODUCTS, json=body, headers=ws.headers()), 201)


async def party(
    client: httpx.AsyncClient, ws: Workspace, roles: list[str], country: str = "IN", **kw: Any
) -> dict[str, Any]:
    body = {
        "legal_name": kw.pop("legal_name", f"Synthetic Party {uuid.uuid4().hex[:6]}"),
        "roles": roles,
        "country": country,
        **kw,
    }
    return ok(await client.post(f"{API}/parties", json=body, headers=ws.headers()), 201)


def parameters() -> list[dict[str, Any]]:
    return [
        {
            "name": "Assay (GC)",
            "method": "ASTM D2804",
            "unit": "%",
            "min_value": "99.5",
            "typical_value": "99.8",
        },
        {"name": "Water", "method": "ASTM E203", "unit": "%", "max_value": "0.5"},
        {
            "name": "Colour",
            "method": "ASTM D1209",
            "unit": "Hazen",
            "max_value": "10",
            "required": False,
        },
        {"name": "Appearance", "kind": "text", "accepted_values": ["Clear colourless liquid"]},
    ]


async def spec(
    client: httpx.AsyncClient,
    ws: Workspace,
    product_id: str,
    *,
    activate: bool = True,
    effective_from: str = "2026-01-01",
    **kw: Any,
) -> dict[str, Any]:
    body: dict[str, Any] = {"parameters": parameters(), "effective_from": effective_from, **kw}
    created = ok(
        await client.post(f"{PRODUCTS}/{product_id}/specs", json=body, headers=ws.headers()), 201
    )
    if not activate:
        return created
    return ok(
        await client.patch(
            f"{PRODUCTS}/{product_id}/specs/{created['id']}",
            json={"status": "active"},
            headers={**ws.headers(), **match(created["version"])},
        )
    )


def param_id(s: dict[str, Any], name: str) -> str:
    return str(next(p["id"] for p in s["parameters"] if p["name"] == name))


def passing(s: dict[str, Any]) -> list[dict[str, Any]]:
    return [
        {"spec_parameter_id": param_id(s, "Assay (GC)"), "result": "99.82"},
        {"spec_parameter_id": param_id(s, "Water"), "result": "< 0.05"},
        {"spec_parameter_id": param_id(s, "Appearance"), "result": "Clear colourless liquid"},
    ]


async def purchase_order(
    client: httpx.AsyncClient,
    ws: Workspace,
    supplier_id: str,
    product_id: str,
    *,
    price: str = "0.9500",
    issue: bool = True,
) -> dict[str, Any]:
    po = ok(
        await client.post(
            PO,
            json={
                "supplier_id": supplier_id,
                "currency": "USD",
                "lines": [
                    {
                        "product_id": product_id,
                        "description": "Acetone 99.5% min (synthetic)",
                        "quantity": "16000",
                        "unit": "KGM",
                        "unit_price": price,
                    }
                ],
            },
            headers=ws.headers(),
        ),
        201,
    )
    if issue:
        po = ok(
            await client.post(
                f"{PO}/{po['id']}/transitions", json={"to": "issued"}, headers=ws.headers()
            )
        )
    return po


async def inspection(
    client: httpx.AsyncClient, ws: Workspace, product_id: str, **kw: Any
) -> dict[str, Any]:
    body: dict[str, Any] = {
        "product_id": product_id,
        "inspection_type": "incoming",
        "inspected_on": "2026-11-25",
        "batch_number": f"B-{uuid.uuid4().hex[:6].upper()}",
        **kw,
    }
    return ok(await client.post(INSPECTIONS, json=body, headers=ws.headers()), 201)


async def patch_inspection(
    client: httpx.AsyncClient,
    ws: Workspace,
    insp: dict[str, Any],
    body: dict[str, Any],
    status: int = 200,
    headers: dict[str, str] | None = None,
) -> dict[str, Any]:
    r = await client.patch(
        f"{INSPECTIONS}/{insp['id']}",
        json=body,
        headers={**(headers or ws.headers()), **match(insp["version"])},
    )
    if status != 200:
        assert r.status_code == status, r.text
        return dict(r.json())
    return ok(r)
