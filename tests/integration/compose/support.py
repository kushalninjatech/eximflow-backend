"""Synthetic master data through the public API, for the drafting and follow-up tests."""

from __future__ import annotations

import uuid
from dataclasses import dataclass
from datetime import datetime, timedelta
from typing import Any

import httpx

from app.core import clock
from tests.integration.conftest import Workspace
from tests.integration.orders_support import QT, sent_quotation

GEN = "/api/v1/documents/generate"
GENERATED = "/api/v1/generated-documents"
TEMPLATES = "/api/v1/document-templates"
FOLLOW_UPS = "/api/v1/follow-ups"


async def post(
    client: httpx.AsyncClient, ws: Workspace, url: str, body: dict[str, Any], code: int = 201
) -> dict[str, Any]:
    r = await client.post(url, json=body, headers=ws.headers())
    assert r.status_code == code, r.text
    data: dict[str, Any] = r.json()
    return data


async def get(client: httpx.AsyncClient, ws: Workspace, url: str) -> Any:
    r = await client.get(url, headers=ws.headers())
    assert r.status_code == 200, r.text
    return r.json()


def mt700(tag: str, amount: str = "25000,00") -> str:
    return (
        f":20:SYN/LC/{tag}\n:31C:261101\n:31D:271231HAMBURG\n:32B:USD{amount}\n:39A:5/5\n"
        ":44C:271130\n:45A:ACETONE 99.5 PCT MIN IN 160 KG DRUMS AS PER PROFORMA INVOICE\n"
    )


@dataclass(frozen=True)
class World:
    customer: str
    notify: str
    forwarder: str
    product: str
    sales_order: dict[str, Any]
    shipment: dict[str, Any]
    lines: list[dict[str, Any]]
    booking: dict[str, Any]
    containers: list[dict[str, Any]]
    contacts: dict[str, str]
    lc: dict[str, Any] | None


async def party(
    client: httpx.AsyncClient,
    ws: Workspace,
    name: str,
    roles: list[str],
    country: str,
    *,
    address: dict[str, Any] | None = None,
    **kw: Any,
) -> str:
    created = await post(
        client,
        ws,
        "/api/v1/parties",
        {"legal_name": name, "roles": roles, "country": country, **kw},
    )
    if address is not None:
        await post(
            client,
            ws,
            f"/api/v1/parties/{created['id']}/addresses",
            {"kind": "registered", "country": country, "is_default": True, **address},
        )
    return str(created["id"])


async def world(
    client: httpx.AsyncClient,
    ws: Workspace,
    *,
    lc_amount: str | None = None,
    owner_id: uuid.UUID | None = None,
    etd: datetime | None = None,
    si_cutoff: datetime | None = None,
    lc_text: str | None = None,
) -> World:
    tag = uuid.uuid4().hex[:6]
    customer = await party(
        client,
        ws,
        f"Rhein <Synthetic> Chemie & Co. GmbH {tag}",
        ["customer"],
        "DE",
        address={
            "line1": "Industriestraße 7",
            "line2": 'Halle 3 "Nord"',
            "city": "Hamburg",
            "postal_code": "20457",
        },
        language="de",
    )
    notify = await party(
        client,
        ws,
        f"Synthetic Customs Brokers {tag}",
        ["notify_party"],
        "DE",
        address={"line1": "Kai 1", "city": "Hamburg", "postal_code": "20459"},
    )
    forwarder = await party(
        client,
        ws,
        f"BlueWave Synthetic Logistics {tag}",
        ["freight_forwarder"],
        "IN",
        preferred_channel="email",
    )
    ravi = await post(
        client,
        ws,
        f"/api/v1/parties/{forwarder}/contacts",
        {"name": "Ravi", "email": f"ravi.{tag}@example.test", "whatsapp": "+919800000001"},
    )
    anna = await post(
        client,
        ws,
        f"/api/v1/parties/{forwarder}/contacts",
        {"name": "Anna", "email": f"anna.{tag}@example.test", "is_primary": True},
    )
    product = await post(
        client,
        ws,
        "/api/v1/products",
        {
            "sku": f"ACE-{tag}",
            "name": "Acetone 99.5% (synthetic)",
            "category": "chemicals",
            "unit": "KGM",
        },
    )
    q = await sent_quotation(
        client,
        ws,
        customer,
        [
            {
                "product_id": product["id"],
                "description": "Acetone 99.5% min, 160 kg drums",
                "quantity": "16000",
                "unit": "KGM",
                "unit_price": "1.2500",
            }
        ],
        currency="USD",
        incoterm="FOB",
        incoterm_place="Nhava Sheva",
        payment_terms="30% advance, 70% against BL copy",
    )
    accepted = await post(client, ws, f"{QT}/{q['id']}/accept", {"customer_po_number": f"PO-{tag}"})
    so = accepted["sales_order"]
    lc = None
    if lc_text is not None:
        lc = await post(client, ws, "/api/v1/letters-of-credit", {"mt700": lc_text.format(tag=tag)})
    elif lc_amount is not None:
        lc = await post(client, ws, "/api/v1/letters-of-credit", {"mt700": mt700(tag, lc_amount)})
    body: dict[str, Any] = {
        "customer_id": customer,
        "notify_party_id": notify,
        "origin_country": "IN",
        "destination_country": "DE",
        "pol": "INNSA",
        "pod": "DEHAM",
        "incoterm": "FOB",
        "incoterm_place": "Nhava Sheva",
        "payment_method": "lc_sight" if lc else "advance",
        "sales_order_id": so["id"],
        "lc_id": lc["id"] if lc else None,
        "owner_user_id": str(owner_id) if owner_id else None,
    }
    if lc:
        body["consignee_text"] = "TO THE ORDER OF SYNTHETIC BANK AG\nHAMBURG"
    shipment = await post(client, ws, "/api/v1/shipments", body)
    sid = shipment["id"]
    line = await post(
        client,
        ws,
        f"/api/v1/shipments/{sid}/lines",
        {
            "product_id": product["id"],
            "sales_order_line_id": so["lines"][0]["id"],
            "description": "Acetone 99.5% min, 160 kg drums",
            "hs_code": "2914.11",
            "quantity": "16000",
            "quantity_unit": "KGM",
            "packages_count": 100,
            "package_type": "DR",
            "net_weight": "16000",
            "gross_weight": "17250.5",
            "weight_unit": "KGM",
            "value_amount": "20000.00",
            "value_currency": "USD",
            "origin_country": "IN",
            "marks_and_numbers": "RSC/HAM/1-100",
        },
    )
    start = etd or clock.now() + timedelta(days=20)
    booking = await post(
        client,
        ws,
        f"/api/v1/shipments/{sid}/bookings",
        {
            "forwarder_id": forwarder,
            "booking_number": f"BKG-{tag}",
            "vessel_name": "SYNTHETIC STAR",
            "voyage_no": "026W",
            "etd": start.isoformat(),
            "si_cutoff": (si_cutoff or start - timedelta(days=3)).isoformat(),
            "vgm_cutoff": (start - timedelta(days=2)).isoformat(),
            "status": "confirmed",
        },
    )
    container = await post(
        client,
        ws,
        f"/api/v1/shipments/{sid}/containers",
        {
            "booking_id": booking["id"],
            "container_number": "MSKU1234565",
            "size_type": "22G1",
            "seal_numbers": ["SL-001", "SL-002"],
            "tare_weight": "2200",
            "vgm_weight": "19450.5",
            "weight_unit": "KGM",
            "vgm_method": "method_2",
        },
    )
    await post(
        client,
        ws,
        f"/api/v1/shipments/{sid}/containers/{container['id']}/contents",
        {
            "shipment_line_id": line["id"],
            "packages_count": 100,
            "net_weight": "16000",
            "gross_weight": "17250.5",
            "weight_unit": "KGM",
        },
    )
    shipment = await get(client, ws, f"/api/v1/shipments/{sid}")
    containers = await get(client, ws, f"/api/v1/shipments/{sid}/containers")
    return World(
        customer=customer,
        notify=notify,
        forwarder=forwarder,
        product=str(product["id"]),
        sales_order=so,
        shipment=shipment,
        lines=[line],
        booking=booking,
        containers=containers,
        contacts={"ravi": str(ravi["id"]), "anna": str(anna["id"])},
        lc=lc,
    )


async def generate(
    client: httpx.AsyncClient,
    ws: Workspace,
    doc_type: str,
    *,
    shipment_id: str | None = None,
    sales_order_id: str | None = None,
    code: int = 201,
    headers: dict[str, str] | None = None,
    **kw: Any,
) -> dict[str, Any]:
    body: dict[str, Any] = {"type": doc_type, **kw}
    if shipment_id:
        body["shipment_id"] = shipment_id
    if sales_order_id:
        body["sales_order_id"] = sales_order_id
    r = await client.post(GEN, json=body, headers=headers or ws.headers())
    assert r.status_code == code, r.text
    data: dict[str, Any] = r.json()
    return data
