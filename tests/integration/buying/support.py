"""Builders for the buying and stock API tests (ADRs 0139-0141): a foreign supplier, products with
unit conversions, issued import purchase orders, receipts, sales orders and shipments. Synthetic
data only."""

from __future__ import annotations

import uuid
from dataclasses import dataclass
from datetime import UTC, date, datetime
from typing import Any

import httpx

from app.core.constants import ActorType
from app.core.tenancy import TenantContext
from tests.integration.conftest import Workspace

API = "/api/v1"
PO = f"{API}/orders/purchase-orders"
SO = f"{API}/orders/sales-orders"
GRN = f"{API}/goods-receipts"
LOTS = f"{API}/lots"
STOCK = f"{API}/stock"
FEFO_URL = f"{API}/stock/fefo-suggestion"
BILLS = f"{API}/vendor-bills"
SETTINGS = f"{API}/settings/purchasing"
SHIP = f"{API}/shipments"

NOW = datetime(2026, 12, 2, 9, 30, tzinfo=UTC)
TODAY = NOW.date()
# A warehouse location (a masters-ext `locations.id`; any UUID until both are merged).
LOCATIONS = f"{API}/locations"


async def warehouse(client: httpx.AsyncClient, ws: Workspace, code: str = "WH-MAIN") -> str:
    """The workspace's warehouse location `code` (masters-ext, ADR 0130), created on first use."""
    found = ok(await client.get(LOCATIONS, params={"q": code}, headers=ws.headers()))
    for location in found["items"]:
        if location["code"] == code:
            return str(location["id"])
    body = {
        "code": code,
        "name": f"Synthetic warehouse {code}",
        "kind": "warehouse",
        "line1": "Plot 9, Synthetic Logistics Park",
        "city": "Navi Mumbai",
        "country": "IN",
    }
    return str((await post(client, LOCATIONS, body, ws.headers()))["id"])


def ctx(ws: Workspace) -> TenantContext:
    return TenantContext(tenant_id=ws.tenant_id, actor_type=ActorType.SYSTEM)


def if_match(headers: dict[str, str], version: int) -> dict[str, str]:
    return {**headers, "If-Match": f'W/"{version}"'}


def ok(r: httpx.Response, code: int = 200) -> Any:
    assert r.status_code == code, r.text
    return r.json() if r.content else None


def problem(r: httpx.Response, status: int, code: str | None = None) -> dict[str, Any]:
    assert r.status_code == status, r.text
    body: dict[str, Any] = r.json()
    if code is not None:
        assert (body.get("details") or {}).get("code") == code, body
    return body


async def post(
    client: httpx.AsyncClient,
    url: str,
    body: dict[str, Any],
    headers: dict[str, str],
    code: int = 201,
) -> Any:
    return ok(await client.post(url, json=body, headers=headers), code)


async def party(
    client: httpx.AsyncClient, ws: Workspace, name: str, roles: list[str], country: str
) -> str:
    tag = uuid.uuid4().hex[:6]
    body = {"legal_name": f"{name} {tag}", "roles": roles, "country": country}
    return str((await post(client, f"{API}/parties", body, ws.headers()))["id"])


async def product(
    client: httpx.AsyncClient,
    ws: Workspace,
    name: str = "Sorbitol 70% (synthetic)",
    *,
    unit: str = "KGM",
    bag_kg: str | None = "25",
    drum_kg: str | None = "30",
    hs_code: str = "290544",
) -> str:
    """A product sold in kilograms, packed in 25 kg bags (XBG) and 30 kg drums (XDR)."""
    tag = uuid.uuid4().hex[:6]
    made = await post(
        client,
        f"{API}/products",
        {
            "sku": f"SKU-{tag}",
            "name": name,
            "category": "chemicals",
            "unit": unit,
            "hs_code": hs_code,
        },
        ws.headers(),
    )
    conversions = []
    if bag_kg is not None:
        conversions.append({"unit": "XBG", "factor": bag_kg})
    if drum_kg is not None:
        conversions.append({"unit": "XDR", "factor": drum_kg})
    if conversions:
        ok(
            await client.put(
                f"{API}/products/{made['id']}/units",
                json={"conversions": conversions},
                headers=if_match(ws.headers(), made["version"]),
            )
        )
    return str(made["id"])


@dataclass(frozen=True)
class Masters:
    supplier: str
    local_supplier: str
    customer: str
    sorbitol: str
    citric: str


async def masters(client: httpx.AsyncClient, ws: Workspace) -> Masters:
    return Masters(
        supplier=await party(client, ws, "Ningbo Polyol Synthetic Co", ["supplier"], "CN"),
        local_supplier=await party(client, ws, "Pune Chemicals Synthetic", ["supplier"], "IN"),
        customer=await party(client, ws, "Rotterdam Foods Synthetic BV", ["customer"], "NL"),
        sorbitol=await product(client, ws),
        citric=await product(client, ws, "Citric acid anhydrous (synthetic)", hs_code="291814"),
    )


def po_line(product_id: str, qty: str = "1000", price: str = "2.5000", **kw: Any) -> dict[str, Any]:
    return {
        "product_id": product_id,
        "description": kw.pop("description", "Sorbitol 70% solution"),
        "quantity": qty,
        "unit": kw.pop("unit", "KGM"),
        "unit_price": price,
        **kw,
    }


async def import_po(
    client: httpx.AsyncClient,
    ws: Workspace,
    m: Masters,
    lines: list[dict[str, Any]] | None = None,
    *,
    issue: bool = True,
    **kw: Any,
) -> dict[str, Any]:
    """An import purchase order from the Chinese supplier, FOB Ningbo, in USD (issued)."""
    body: dict[str, Any] = {
        "supplier_id": m.supplier,
        "trade_direction": "import",
        "currency": "USD",
        "incoterm": "FOB",
        "incoterm_place": "Ningbo",
        "port_of_loading": "CNNGB",
        "port_of_discharge": "INNSA",
        "transport_mode": "sea",
        "lines": lines or [po_line(m.sorbitol)],
        **kw,
    }
    po = await post(client, PO, body, ws.headers())
    if issue:
        po = ok(
            await client.post(
                f"{PO}/{po['id']}/transitions", json={"to": "issued"}, headers=ws.headers()
            )
        )
    return dict(po)


def receipt_line(
    po_line_id: str,
    received: str,
    accepted: str | None = None,
    rejected: str = "0",
    **kw: Any,
) -> dict[str, Any]:
    body: dict[str, Any] = {
        "purchase_order_line_id": po_line_id,
        "received_qty": received,
        "accepted_qty": accepted if accepted is not None else received,
        "rejected_qty": rejected,
        **kw,
    }
    return body


async def receive(
    client: httpx.AsyncClient,
    ws: Workspace,
    po: dict[str, Any],
    lines: list[dict[str, Any]],
    headers: dict[str, str] | None = None,
    **kw: Any,
) -> dict[str, Any]:
    if "location_id" not in kw:
        kw["location_id"] = await warehouse(client, ws)
    body: dict[str, Any] = {
        "purchase_order_id": po["id"],
        "destination": "warehouse",
        "location_label": "Bay 3",
        "delivery_reference": f"DN-{uuid.uuid4().hex[:6]}",
        "lines": lines,
        **kw,
    }
    return dict(await post(client, GRN, body, headers or ws.headers()))


def batch(
    number: str, expires: date | None, made: date | None = None, origin: str | None = None
) -> dict[str, Any]:
    out: dict[str, Any] = {"batch_number": number}
    if expires is not None:
        out["expires_on"] = expires.isoformat()
    if made is not None:
        out["manufactured_on"] = made.isoformat()
    if origin is not None:
        out["origin_country"] = origin
    return out


async def sales_order(
    client: httpx.AsyncClient,
    ws: Workspace,
    m: Masters,
    product_id: str,
    qty: str = "500",
    unit: str = "KGM",
) -> dict[str, Any]:
    body = {
        "customer_id": m.customer,
        "currency": "EUR",
        "incoterm": "CIF",
        "incoterm_place": "Rotterdam",
        "freight_amount": "900.00",
        "insurance_amount": "60.00",
        "payment_method": "open_account",
        "lines": [
            {
                "product_id": product_id,
                "description": "Sorbitol 70% solution",
                "quantity": qty,
                "unit": unit,
                "unit_price": "3.1000",
            }
        ],
    }
    return dict(await post(client, SO, body, ws.headers()))


async def opening_lot(
    client: httpx.AsyncClient,
    ws: Workspace,
    product_id: str,
    qty: str,
    *,
    expires: date | None = None,
    made: date | None = None,
    location: str | None = None,
    **kw: Any,
) -> dict[str, Any]:
    body: dict[str, Any] = {
        "product_id": product_id,
        "quantity": qty,
        "location_id": location or await warehouse(client, ws),
        "batch_number": kw.pop("batch_number", f"B-{uuid.uuid4().hex[:5]}"),
        "reason": "Opening balance",
        **kw,
    }
    if expires is not None:
        body["expires_on"] = expires.isoformat()
    if made is not None:
        body["manufactured_on"] = made.isoformat()
    return dict(await post(client, LOTS, body, ws.headers()))
