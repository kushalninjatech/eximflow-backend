"""Builders for the orders API tests: synthetic parties, products and documents."""

from __future__ import annotations

import uuid
from dataclasses import dataclass
from typing import Any

import httpx

from tests.integration.conftest import Workspace

BASE = "/api/v1/orders"
REQ = f"{BASE}/requirements"
QT = f"{BASE}/quotations"
SO = f"{BASE}/sales-orders"
PO = f"{BASE}/purchase-orders"


@dataclass(frozen=True)
class Master:
    customer: str
    customer2: str
    supplier: str
    supplier2: str
    acetone: str
    toluene: str
    cumin: str


async def _post(
    client: httpx.AsyncClient, ws: Workspace, url: str, body: dict[str, Any]
) -> dict[str, Any]:
    r = await client.post(url, json=body, headers=ws.headers())
    assert r.status_code == 201, r.text
    data: dict[str, Any] = r.json()
    return data


async def party(
    client: httpx.AsyncClient, ws: Workspace, name: str, roles: list[str], **kw: Any
) -> str:
    body = {"legal_name": name, "roles": roles, "country": kw.pop("country", "DE"), **kw}
    return str((await _post(client, ws, "/api/v1/parties", body))["id"])


async def product(client: httpx.AsyncClient, ws: Workspace, sku: str, name: str) -> str:
    body = {"sku": sku, "name": name, "category": "chemicals", "unit": "KGM"}
    return str((await _post(client, ws, "/api/v1/products", body))["id"])


async def master(client: httpx.AsyncClient, ws: Workspace) -> Master:
    tag = uuid.uuid4().hex[:6]
    return Master(
        customer=await party(
            client, ws, f"Rhein Chemie Synthetic {tag}", ["customer"], default_currency="EUR"
        ),
        customer2=await party(
            client, ws, f"Busan Textile Synthetic {tag}", ["customer"], country="KR"
        ),
        supplier=await party(
            client, ws, f"Gujarat Solvents Synthetic {tag}", ["supplier"], country="IN"
        ),
        supplier2=await party(
            client, ws, f"Kerala Spice Synthetic {tag}", ["supplier"], country="IN"
        ),
        acetone=await product(client, ws, f"ACE-{tag}", "Acetone 99.5% (synthetic)"),
        toluene=await product(client, ws, f"TOL-{tag}", "Toluene (synthetic)"),
        cumin=await product(client, ws, f"CUM-{tag}", "Cumin seeds (synthetic)"),
    )


def line(
    product_id: str | None,
    qty: str = "1000",
    price: str | None = "1.2500",
    **kw: Any,
) -> dict[str, Any]:
    body: dict[str, Any] = {
        "product_id": product_id,
        "description": kw.pop("description", "Acetone 99.5% min, 160 kg drums"),
        "quantity": qty,
        "unit": "KGM",
        "unit_price": price,
    }
    body.update(kw)
    return body


def quotation_body(customer: str, lines: list[dict[str, Any]], **kw: Any) -> dict[str, Any]:
    body: dict[str, Any] = {
        "customer_id": customer,
        "currency": "USD",
        "incoterm": "FOB",
        "incoterm_place": "Nhava Sheva",
        "lines": lines,
    }
    body.update(kw)
    return body


async def create_quotation(
    client: httpx.AsyncClient, ws: Workspace, customer: str, lines: list[dict[str, Any]], **kw: Any
) -> dict[str, Any]:
    return await _post(client, ws, QT, quotation_body(customer, lines, **kw))


async def transition(
    client: httpx.AsyncClient,
    ws: Workspace,
    url: str,
    to: str,
    reason: str | None = None,
    headers: dict[str, str] | None = None,
) -> httpx.Response:
    body: dict[str, Any] = {"to": to}
    if reason:
        body["reason"] = reason
    return await client.post(f"{url}/transitions", json=body, headers=headers or ws.headers())


async def sent_quotation(
    client: httpx.AsyncClient, ws: Workspace, customer: str, lines: list[dict[str, Any]], **kw: Any
) -> dict[str, Any]:
    q = await create_quotation(client, ws, customer, lines, **kw)
    r = await transition(client, ws, f"{QT}/{q['id']}", "sent")
    assert r.status_code == 200, r.text
    data: dict[str, Any] = r.json()
    return data


async def requirement(
    client: httpx.AsyncClient, ws: Workspace, customer: str | None, **kw: Any
) -> dict[str, Any]:
    body: dict[str, Any] = {
        "customer_id": customer,
        "source_channel": "email",
        "incoterm": "CIF",
        "incoterm_place": "Hamburg",
        "destination_country": "DE",
        "destination_port": "DEHAM",
        "payment_terms": "30% advance, 70% against BL copy",
        "documents_requested": ["Certificate of analysis", "Certificate of origin"],
        "lines": [
            {"description": "Acetone 99.5% min", "quantity": "16000", "unit": "KGM"},
        ],
    }
    body.update(kw)
    return await _post(client, ws, REQ, body)


def if_match(ws: Workspace, version: int) -> dict[str, str]:
    return {**ws.headers(), "If-Match": f'W/"{version}"'}
