"""HTTP helpers: a shipment with a booking and a 40' HC container, parties with email contacts."""

from __future__ import annotations

from datetime import timedelta
from typing import Any

import httpx

from tests.integration.conftest import Workspace
from tests.integration.shipments.conftest import (
    T0,
    URL,
    add_booking,
    add_line,
    iso,
    make_party,
    make_shipment,
)

CONTAINER = "CSQU3054383"


async def contact(client: httpx.AsyncClient, ws: Workspace, party_id: str, email: str) -> str:
    r = await client.post(
        f"/api/v1/parties/{party_id}/contacts",
        json={"name": "Desk", "email": email, "is_primary": True},
        headers=ws.headers(),
    )
    assert r.status_code == 201, r.text
    return str(r.json()["id"])


async def party(
    client: httpx.AsyncClient,
    ws: Workspace,
    name: str,
    role: str,
    *,
    email: str | None = "desk@example.test",
) -> str:
    pid = await make_party(client, ws, name=name, roles=[role], country="DE")
    if email:
        await contact(client, ws, pid, email)
    return pid


async def booked_shipment(client: httpx.AsyncClient, ws: Workspace) -> dict[str, Any]:
    customer = await party(
        client, ws, "Synthetic Buyer GmbH", "customer", email="buyer@example.test"
    )
    s = await make_shipment(client, ws, customer)
    await add_line(client, ws, s["id"])
    carrier = await party(client, ws, "Synthetic Line A/S", "shipping_line")
    booking = await add_booking(
        client,
        ws,
        s["id"],
        carrier,
        etd=T0 + timedelta(days=10),
        booking_number="SYNBK1",
        free_days_destination=5,
    )
    r = await client.post(
        f"{URL}/{s['id']}/containers",
        json={"container_number": CONTAINER, "size_type": "40HC", "booking_id": booking["id"]},
        headers=ws.headers(),
    )
    assert r.status_code == 201, r.text
    return {**s, "carrier_id": carrier, "booking": booking, "customer_id": customer}


def quote_body(provider: str, ocean: str = "1800", **kw: Any) -> dict[str, Any]:
    body: dict[str, Any] = {
        "provider_party_id": provider,
        "origin": "INNSA",
        "destination": "DEHAM",
        "equipment": "40HC",
        "container_count": 1,
        "transit_days": 22,
        "free_days_destination": 7,
        "valid_until": (T0 + timedelta(days=30)).date().isoformat(),
        "charges": [
            {"code": "OCEAN", "side": "freight", "unit_amount": ocean, "currency": "USD"},
            {"code": "BAF", "side": "freight", "unit_amount": "250.50", "currency": "USD"},
            {"code": "THC", "side": "origin", "unit_amount": "180", "currency": "USD"},
            {
                "code": "DOC",
                "side": "origin",
                "basis": "per_bl",
                "unit_amount": "45",
                "currency": "USD",
            },
            {"code": "THC", "side": "destination", "unit_amount": "210", "currency": "USD"},
        ],
    }
    body.update(kw)
    return body


__all__ = ["T0", "URL", "iso"]
