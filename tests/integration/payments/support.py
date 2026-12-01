"""Builders for the payments API tests: synthetic customers with contacts, priced and confirmed
sales orders, shipments, invoices and payments. All data is synthetic."""

from __future__ import annotations

import uuid
from dataclasses import dataclass
from datetime import UTC, datetime
from typing import Any

import httpx

from tests.integration.conftest import Workspace

API = "/api/v1"
INVOICES = f"{API}/invoices"
PAYMENTS = f"{API}/payments"
REALISATION = f"{API}/realisations"
INCENTIVES = f"{API}/incentives"
FX = f"{API}/fx-rates"
SO = f"{API}/orders/sales-orders"
NOW = datetime(2026, 12, 1, 10, 0, tzinfo=UTC)


def ok(r: httpx.Response, code: int = 200) -> dict[str, Any]:
    assert r.status_code == code, r.text
    data: dict[str, Any] = r.json()
    return data


async def post(
    client: httpx.AsyncClient,
    url: str,
    body: dict[str, Any],
    headers: dict[str, str],
    code: int = 201,
) -> dict[str, Any]:
    return ok(await client.post(url, json=body, headers=headers), code)


def if_match(headers: dict[str, str], version: int) -> dict[str, str]:
    return {**headers, "If-Match": f'W/"{version}"'}


async def party(
    client: httpx.AsyncClient,
    ws: Workspace,
    name: str,
    roles: list[str],
    *,
    country: str = "DE",
    contact: bool = True,
    terms: int | None = 30,
) -> str:
    tag = uuid.uuid4().hex[:6]
    body: dict[str, Any] = {
        "legal_name": f"{name} {tag}",
        "roles": roles,
        "country": country,
    }
    if terms is not None:
        body["payment_terms_days"] = terms
    party_id = str((await post(client, f"{API}/parties", body, ws.headers()))["id"])
    if contact:
        await post(
            client,
            f"{API}/parties/{party_id}/contacts",
            {"name": "Anna Synthetic", "email": f"anna-{tag}@example.test", "is_primary": True},
            ws.headers(),
        )
    return party_id


async def customer(client: httpx.AsyncClient, ws: Workspace, **kw: Any) -> str:
    return await party(client, ws, "Rhein Chemie Synthetic GmbH", ["customer"], **kw)


async def product(client: httpx.AsyncClient, ws: Workspace) -> str:
    tag = uuid.uuid4().hex[:6]
    body = {
        "sku": f"ACE-{tag}",
        "name": "Acetone (synthetic)",
        "category": "chemicals",
        "unit": "KGM",
    }
    return str((await post(client, f"{API}/products", body, ws.headers()))["id"])


async def sales_order(
    client: httpx.AsyncClient,
    ws: Workspace,
    customer_id: str,
    *,
    qty: str = "1000",
    price: str = "12.4500",
    currency: str = "USD",
    status: str = "confirmed",
    **kw: Any,
) -> dict[str, Any]:
    """A priced FOB sales order, with its PI issued and (by default) confirmed by the buyer."""
    product_id = await product(client, ws)
    body: dict[str, Any] = {
        "customer_id": customer_id,
        "currency": currency,
        "incoterm": "FOB",
        "incoterm_place": "Nhava Sheva",
        "customer_po_number": f"PO-{uuid.uuid4().hex[:5].upper()}",
        "lines": [
            {
                "product_id": product_id,
                "description": "Acetone 99.5% min, 160 kg drums",
                "quantity": qty,
                "unit": "KGM",
                "unit_price": price,
            }
        ],
        **kw,
    }
    so = await post(client, SO, body, ws.headers())
    if status == "draft":
        return so
    so = await post(client, f"{SO}/{so['id']}/issue-proforma", {}, ws.headers(), code=200)
    if status == "pi_issued":
        return so
    return await post(
        client, f"{SO}/{so['id']}/transitions", {"to": "confirmed"}, ws.headers(), code=200
    )


async def shipment(
    client: httpx.AsyncClient, ws: Workspace, customer_id: str, so_id: str | None, **kw: Any
) -> dict[str, Any]:
    body: dict[str, Any] = {
        "customer_id": customer_id,
        "destination_country": "DE",
        "incoterm": "FOB",
        "payment_method": "open_account",
        "sales_order_id": so_id,
        **kw,
    }
    return await post(client, f"{API}/shipments", body, ws.headers())


async def invoice(
    client: httpx.AsyncClient,
    ws: Workspace,
    so_id: str,
    headers: dict[str, str] | None = None,
    **kw: Any,
) -> dict[str, Any]:
    return await post(client, INVOICES, {"sales_order_id": so_id, **kw}, headers or ws.headers())


async def payment(
    client: httpx.AsyncClient,
    ws: Workspace,
    amount: str,
    headers: dict[str, str] | None = None,
    **kw: Any,
) -> dict[str, Any]:
    body: dict[str, Any] = {"amount": amount, "currency": "USD", "value_date": "2026-12-01", **kw}
    return await post(client, PAYMENTS, body, headers or ws.headers())


@dataclass(frozen=True)
class Receivable:
    customer_id: str
    so: dict[str, Any]
    invoice: dict[str, Any]


async def receivable(
    client: httpx.AsyncClient, ws: Workspace, *, price: str = "12.4500", **kw: Any
) -> Receivable:
    """One customer, one confirmed order (USD 12,450.00 by default), one commercial invoice."""
    cust = await customer(client, ws)
    so = await sales_order(client, ws, cust, price=price)
    inv = await invoice(client, ws, so["id"], **kw)
    return Receivable(cust, so, inv)
