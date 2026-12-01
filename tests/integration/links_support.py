"""Real records for tests that link to other modules (ADR 0040: links are foreign keys now)."""

from __future__ import annotations

import uuid
from typing import Any

import httpx

from tests.integration.conftest import Workspace
from tests.integration.orders_support import PO, SO, line, master


async def new_shipment(client: httpx.AsyncClient, ws: Workspace, **overrides: Any) -> uuid.UUID:
    """A synthetic customer and an export shipment (IN -> DE, CIF, LC at sight)."""
    tag = uuid.uuid4().hex[:6]
    r = await client.post(
        "/api/v1/parties",
        json={"legal_name": f"Synthetic Buyer {tag} GmbH", "roles": ["customer"], "country": "DE"},
        headers=ws.headers(),
    )
    assert r.status_code == 201, r.text
    body: dict[str, Any] = {
        "customer_id": r.json()["id"],
        "destination_country": "DE",
        "origin_country": "IN",
        "pol": "INNSA",
        "pod": "DEHAM",
        "incoterm": "CIF",
        "incoterm_place": "Hamburg",
        "payment_method": "lc_sight",
        **overrides,
    }
    r = await client.post("/api/v1/shipments", json=body, headers=ws.headers())
    assert r.status_code == 201, r.text
    return uuid.UUID(r.json()["id"])


async def new_sales_order(client: httpx.AsyncClient, ws: Workspace) -> uuid.UUID:
    """A draft sales order for a synthetic customer."""
    m = await master(client, ws)
    r = await client.post(
        SO,
        json={
            "customer_id": m.customer,
            "currency": "USD",
            "incoterm": "FOB",
            "incoterm_place": "Nhava Sheva",
            "lines": [line(m.acetone)],
        },
        headers=ws.headers(),
    )
    assert r.status_code == 201, r.text
    return uuid.UUID(r.json()["id"])


async def new_purchase_order(client: httpx.AsyncClient, ws: Workspace) -> uuid.UUID:
    """A draft purchase order to a synthetic supplier."""
    m = await master(client, ws)
    r = await client.post(
        PO,
        json={"supplier_id": m.supplier, "currency": "USD", "lines": [line(m.acetone)]},
        headers=ws.headers(),
    )
    assert r.status_code == 201, r.text
    return uuid.UUID(r.json()["id"])
