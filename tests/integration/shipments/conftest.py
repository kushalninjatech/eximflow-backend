"""Helpers for shipment API tests: synthetic parties and shipments built through the API."""

from __future__ import annotations

from datetime import datetime, timedelta
from typing import Any

import httpx

from app.core import clock
from tests.integration.conftest import Workspace

URL = "/api/v1/shipments"
# A shipment's tasks live on the generic tasks API (ADR 0081; the coordinator still writes them).
TASKS = "/api/v1/tasks"
# API tests run on the real clock; dates are relative to it.
T0 = clock.now().replace(microsecond=0)


def iso(dt: datetime) -> str:
    return dt.isoformat()


def task_body(shipment_id: str, /, **fields: Any) -> dict[str, Any]:
    """`POST /tasks` body for a task on a shipment."""
    return {"subject_type": "shipment", "subject_id": shipment_id, **fields}


async def make_party(
    client: httpx.AsyncClient,
    ws: Workspace,
    *,
    name: str = "Synthetic Buyer GmbH",
    roles: list[str] | None = None,
    country: str = "DE",
) -> str:
    r = await client.post(
        "/api/v1/parties",
        json={"legal_name": name, "roles": roles or ["customer"], "country": country},
        headers=ws.headers(),
    )
    assert r.status_code == 201, r.text
    return str(r.json()["id"])


def shipment_body(customer_id: str, /, **overrides: Any) -> dict[str, Any]:
    body: dict[str, Any] = {
        "customer_id": customer_id,
        "destination_country": "DE",
        "origin_country": "IN",
        "pol": "INNSA",
        "pod": "DEHAM",
        "incoterm": "CIF",
        "incoterm_place": "Hamburg",
        "payment_method": "lc_sight",
    }
    body.update(overrides)
    return body


async def make_shipment(
    client: httpx.AsyncClient,
    ws: Workspace,
    customer_id: str | None = None,
    **overrides: Any,
) -> dict[str, Any]:
    cid = customer_id or await make_party(client, ws)
    r = await client.post(URL, json=shipment_body(cid, **overrides), headers=ws.headers())
    assert r.status_code == 201, r.text
    return dict(r.json())


def line_body(**overrides: Any) -> dict[str, Any]:
    body: dict[str, Any] = {
        "description": "Synthetic resin, 25 kg bags",
        "hs_code": "3907.30",
        "quantity": "20000",
        "quantity_unit": "KGM",
        "packages_count": 800,
        "package_type": "BG",
        "net_weight": "20000",
        "gross_weight": "20400",
        "weight_unit": "KGM",
        "value_amount": "45000.50",
        "value_currency": "USD",
    }
    body.update(overrides)
    return body


async def add_line(
    client: httpx.AsyncClient, ws: Workspace, shipment_id: str, **overrides: Any
) -> dict[str, Any]:
    r = await client.post(
        f"{URL}/{shipment_id}/lines", json=line_body(**overrides), headers=ws.headers()
    )
    assert r.status_code == 201, r.text
    return dict(r.json())


def booking_body(
    carrier_id: str, *, etd: datetime = T0 + timedelta(days=10), **overrides: Any
) -> dict[str, Any]:
    body: dict[str, Any] = {
        "carrier_id": carrier_id,
        "booking_request_ref": "REQ-SYN-1",
        "vessel_name": "SYNTHETIC STAR",
        "voyage_no": "612W",
        "etd": iso(etd),
        "eta": iso(etd + timedelta(days=21)),
        "si_cutoff": iso(etd - timedelta(days=3)),
        "vgm_cutoff": iso(etd - timedelta(days=2)),
        "cy_cutoff": iso(etd - timedelta(days=1)),
    }
    body.update(overrides)
    return body


async def add_booking(
    client: httpx.AsyncClient,
    ws: Workspace,
    shipment_id: str,
    carrier_id: str | None = None,
    **overrides: Any,
) -> dict[str, Any]:
    carrier = carrier_id or await make_party(
        client, ws, name="Synthetic Line A/S", roles=["shipping_line"], country="DK"
    )
    r = await client.post(
        f"{URL}/{shipment_id}/bookings",
        json=booking_body(carrier, **overrides),
        headers=ws.headers(),
    )
    assert r.status_code == 201, r.text
    return dict(r.json())


async def transition(
    client: httpx.AsyncClient,
    ws: Workspace,
    shipment_id: str,
    track: str,
    to: str,
    reason: str | None = None,
    headers: dict[str, str] | None = None,
) -> httpx.Response:
    """Move a status track (`shipment` for hold / resume / close / cancel), ADR 0071."""
    body: dict[str, Any] = {"track": track, "to": to}
    if reason is not None:
        body["reason"] = reason
    return await client.post(
        f"{URL}/{shipment_id}/transitions", json=body, headers={**ws.headers(), **(headers or {})}
    )


async def milestone(
    client: httpx.AsyncClient, ws: Workspace, shipment_id: str, code: str, at: datetime
) -> None:
    r = await client.post(
        f"{URL}/{shipment_id}/milestones",
        json={"code": code, "actual_at": iso(at)},
        headers=ws.headers(),
    )
    assert r.status_code == 200, r.text


async def waive_all(
    client: httpx.AsyncClient, ws: Workspace, shipment_id: str, *, every: bool = False
) -> None:
    """Waive every required document that blocks the customs filing (ADR 0041), or with
    `every` every mandatory one not approved yet (the full set: documents track approved)."""
    r = await client.get(f"{URL}/{shipment_id}/requirements", headers=ws.headers())
    assert r.status_code == 200, r.text
    codes = list(r.json()["outstanding_for_customs"])
    if every:
        codes = [
            d["document_type_code"]
            for d in r.json()["documents"]
            if d["level"] == "mandatory" and d["status"] not in ("approved", "waived")
        ]
    for code in codes:
        w = await client.post(
            f"{URL}/{shipment_id}/requirements/{code}/waive",
            json={"reason": "Synthetic: not needed for this test"},
            headers=ws.headers(),
        )
        assert w.status_code == 200, w.text


async def detail(client: httpx.AsyncClient, ws: Workspace, shipment_id: str) -> dict[str, Any]:
    r = await client.get(f"{URL}/{shipment_id}", headers=ws.headers())
    assert r.status_code == 200, r.text
    return dict(r.json())


def states(shipment: dict[str, Any]) -> dict[str, str]:
    """The four track states plus status and phase, for compact asserts."""
    out = {k: str(v["state"]) for k, v in shipment["tracks"].items()}
    out["status"] = shipment["status"]
    out["phase"] = shipment["phase"]
    return out
