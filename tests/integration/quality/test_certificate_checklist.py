"""Product certificates on a shipment's checklist (ADR 0134 §4): a destination or buyer that asks
for a certificate shows it on the checklist, and it counts as approved only while every product
on the shipment holds a valid one accepted at the destination."""

from __future__ import annotations

from typing import Any

import httpx
import pytest

from app.core import clock
from tests.integration.conftest import Workspace
from tests.integration.quality.support import API, PRODUCTS, match, ok, party, product

pytestmark = pytest.mark.asyncio

SHIP = f"{API}/shipments"


def requirement(checklist: dict[str, Any], code: str) -> dict[str, Any] | None:
    return next((d for d in checklist["documents"] if d["document_type_code"] == code), None)


async def shipment_with(
    client: httpx.AsyncClient, ws: Workspace, products: list[str], destination: str = "AE"
) -> str:
    buyer = await party(client, ws, ["customer"], country=destination)
    s = ok(
        await client.post(
            SHIP,
            json={
                "customer_id": buyer["id"],
                "destination_country": destination,
                "incoterm": "FOB",
                "incoterm_place": "Nhava Sheva",
                "payment_method": "open_account",
            },
            headers=ws.headers(),
        ),
        201,
    )
    for product_id in products:
        ok(
            await client.post(
                f"{SHIP}/{s['id']}/lines",
                json={
                    "product_id": product_id,
                    "description": "Gelatin, bovine (synthetic)",
                    "quantity": "1000",
                    "quantity_unit": "KGM",
                },
                headers=ws.headers(),
            ),
            201,
        )
    return str(s["id"])


async def halal(
    client: httpx.AsyncClient, ws: Workspace, product_id: str, **kw: Any
) -> dict[str, Any]:
    return ok(
        await client.post(
            f"{PRODUCTS}/{product_id}/certificates",
            json={"certificate_type": "halal", "number": "HC-1", **kw},
            headers=ws.headers(),
        ),
        201,
    )


async def test_a_gcc_destination_asks_for_halal_and_valid_product_certificates_cover_it(
    client: httpx.AsyncClient, ws: Workspace
) -> None:
    flags = {"attributes": {"flags": ["animal_origin", "food"]}, "category": "food"}
    a = await product(client, ws, **flags)
    b = await product(client, ws, **flags)
    sid = await shipment_with(client, ws, [a["id"], b["id"]])
    checklist = ok(await client.get(f"{SHIP}/{sid}/requirements", headers=ws.headers()))
    row = requirement(checklist, "HALAL")
    assert row is not None, [d["document_type_code"] for d in checklist["documents"]]
    assert row["status"] == "missing"
    assert row["reasons"][0]["pack_code"] == "GCC"

    today = clock.now().date()
    first = await halal(
        client, ws, a["id"], valid_to=today.replace(year=today.year + 1).isoformat()
    )
    row = requirement(
        ok(await client.get(f"{SHIP}/{sid}/requirements", headers=ws.headers())), "HALAL"
    )
    assert row is not None
    assert row["status"] == "missing"

    # b's certificate is only accepted in Malaysia: still not covered for the UAE.
    second = await halal(client, ws, b["id"], markets=["MY"])
    row = requirement(
        ok(await client.get(f"{SHIP}/{sid}/requirements", headers=ws.headers())), "HALAL"
    )
    assert row is not None
    assert row["status"] == "missing"
    second = ok(
        await client.patch(
            f"{PRODUCTS}/{b['id']}/certificates/{second['id']}",
            json={"markets": ["GCC", "MY"]},
            headers={**ws.headers(), **match(second["version"])},
        )
    )
    row = requirement(
        ok(await client.get(f"{SHIP}/{sid}/requirements", headers=ws.headers())), "HALAL"
    )
    assert row is not None
    assert row["status"] == "approved"
    # A certificate without a file still counts; the one expiring first is shown.
    assert row["current_document_id"] is None
    assert first["id"]

    # Archiving one certificate uncovers the requirement.
    r = await client.delete(
        f"{PRODUCTS}/{b['id']}/certificates/{second['id']}",
        headers={**ws.headers(), **match(second["version"])},
    )
    assert r.status_code == 204
    row = requirement(
        ok(await client.get(f"{SHIP}/{sid}/requirements", headers=ws.headers())), "HALAL"
    )
    assert row is not None
    assert row["status"] == "missing"


async def test_an_expired_certificate_does_not_count(
    client: httpx.AsyncClient, ws: Workspace
) -> None:
    p = await product(client, ws, attributes={"flags": ["animal_origin"]}, category="food")
    sid = await shipment_with(client, ws, [p["id"]], destination="SA")
    await halal(client, ws, p["id"], valid_to="2020-01-31")
    row = requirement(
        ok(await client.get(f"{SHIP}/{sid}/requirements", headers=ws.headers())), "HALAL"
    )
    assert row is not None
    assert row["status"] == "missing"


async def test_a_buyer_rule_for_a_gmp_certificate_is_covered_by_the_products_one(
    client: httpx.AsyncClient, ws: Workspace
) -> None:
    p = await product(client, ws)
    buyer = await party(client, ws, ["customer"], country="DE")
    rule = await client.post(
        f"{API}/parties/{buyer['id']}/document-requirements",
        json={"document_type_code": "GMP_CERT", "needed_by_stage": "docs"},
        headers=ws.headers(),
    )
    assert rule.status_code == 201, rule.text
    s = ok(
        await client.post(
            SHIP,
            json={
                "customer_id": buyer["id"],
                "destination_country": "DE",
                "incoterm": "FOB",
                "incoterm_place": "Nhava Sheva",
                "payment_method": "open_account",
            },
            headers=ws.headers(),
        ),
        201,
    )
    ok(
        await client.post(
            f"{SHIP}/{s['id']}/lines",
            json={
                "product_id": p["id"],
                "description": "API (synthetic)",
                "quantity": "50",
                "quantity_unit": "KGM",
            },
            headers=ws.headers(),
        ),
        201,
    )
    row = requirement(
        ok(await client.get(f"{SHIP}/{s['id']}/requirements", headers=ws.headers())), "GMP_CERT"
    )
    assert row is not None
    assert row["status"] == "missing"
    upload = await client.post(
        f"{API}/documents",
        files={"file": ("gmp.pdf", b"%PDF-1.4\n% synthetic gmp\n%%EOF\n", "application/pdf")},
        data={"document_type_code": "GMP_CERT"},
        headers=ws.headers(),
    )
    assert upload.status_code in (200, 201), upload.text
    cert = ok(
        await client.post(
            f"{PRODUCTS}/{p['id']}/certificates",
            json={"certificate_type": "gmp", "document_id": upload.json()["id"]},
            headers=ws.headers(),
        ),
        201,
    )
    row = requirement(
        ok(await client.get(f"{SHIP}/{s['id']}/requirements", headers=ws.headers())), "GMP_CERT"
    )
    assert row is not None
    assert (row["status"], row["current_document_id"]) == ("approved", cert["document_id"])
