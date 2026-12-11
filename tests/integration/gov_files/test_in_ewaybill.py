"""India e-way bill upload file (#639) through #339's API with the real IN pack: an export
invoice on a shipment whose pre-carriage trip ends at the port of exit becomes the stored JSON;
the trip is the export shipment's latest pre-carriage trip (an import shipment keeps #339's
choice); an invoice whose shipment has no such trip answers 422.

Synthetic data only: the seller GSTIN is `tests.access_support.GSTIN`, names, addresses and PIN
codes are invented. The file format is cited in `app/packs/in_/gov_files.py`."""

from __future__ import annotations

import json
import uuid
from collections.abc import Iterator
from decimal import Decimal
from typing import Any

import httpx
import pytest
from fastapi import FastAPI
from sqlalchemy import text

from app.api.deps import get_object_storage
from app.clients.storage.fake import FakeStorage
from app.core import clock
from app.db.session import tenant_session
from app.repositories.gov_file import GovFileRepository
from tests.access_support import GSTIN
from tests.integration.conftest import Workspace
from tests.integration.gov_files.test_in_einvoice_upload import (
    BUYER_ADDRESS,
    DESCRIPTION,
    HS,
    company,
)
from tests.integration.payments.money_support import ctx, rows
from tests.integration.payments.support import API, NOW, SO, invoice, ok, post, shipment

GENERATE = f"{API}/gov-files/generate"
KINDS = f"{API}/gov-files/kinds"
KIND = "IN_EWAYBILL_JSON"
PORT = {"to_postal_code": "370 421", "to_region": "in-gj", "distance_km": 312}


@pytest.fixture(autouse=True)
def frozen() -> Iterator[None]:
    with clock.frozen_at(NOW):
        yield


@pytest.fixture
def storage() -> FakeStorage:
    return FakeStorage()


@pytest.fixture
def app(app: FastAPI, storage: FakeStorage) -> FastAPI:
    app.dependency_overrides[get_object_storage] = lambda: storage
    return app


# ---------------------------------------------------------------- builders


async def export_invoice(
    client: httpx.AsyncClient, ws: Workspace
) -> tuple[dict[str, Any], dict[str, Any]]:
    """An issued USD invoice under EXPORT_LUT on an export shipment to a German buyer."""
    name = f"Rhein Chemie Synthetic GmbH {uuid.uuid4().hex[:6]}"
    customer = await post(
        client,
        f"{API}/parties",
        {"legal_name": name, "roles": ["customer"], "country": "DE", "payment_terms_days": 30},
        ws.headers(),
    )
    await post(client, f"{API}/parties/{customer['id']}/addresses", BUYER_ADDRESS, ws.headers())
    product = await post(
        client,
        f"{API}/products",
        {
            "sku": f"ACE-{uuid.uuid4().hex[:6]}",
            "name": "Acetone (synthetic)",
            "category": "chemicals",
            "unit": "KGM",
            "hs_code": HS,
        },
        ws.headers(),
    )
    so = await post(
        client,
        SO,
        {
            "customer_id": customer["id"],
            "currency": "USD",
            "incoterm": "FOB",
            "incoterm_place": "Mundra",
            "customer_po_number": f"PO-{uuid.uuid4().hex[:5].upper()}",
            "lines": [
                {
                    "product_id": product["id"],
                    "description": DESCRIPTION,
                    "quantity": "1000",
                    "unit": "KGM",
                    "unit_price": "12.4500",
                    "tax_rate_pct": "18",
                }
            ],
        },
        ws.headers(),
    )
    so = await post(client, f"{SO}/{so['id']}/issue-proforma", {}, ws.headers(), code=200)
    so = await post(
        client, f"{SO}/{so['id']}/transitions", {"to": "confirmed"}, ws.headers(), code=200
    )
    shp = await shipment(client, ws, customer["id"], so["id"])
    inv = await invoice(client, ws, so["id"], shipment_id=shp["id"])
    assert inv["tax_treatment_code"] == "EXPORT_LUT"
    return inv, shp


async def add_trip(
    client: httpx.AsyncClient, ws: Workspace, shp: dict[str, Any], leg: str, **kw: Any
) -> dict[str, Any]:
    body = {
        "leg": leg,
        "transporter_name": "Synthetic Roadways",
        "vehicle_number": "GJ 06 AB 1234",
        "from_place": "Synthetic works, Ankleshwar",
        "to_place": "Synthetic port terminal" if leg == "pre_carriage" else "Buyer warehouse",
        **kw,
    }
    r = await client.post(f"{API}/shipments/{shp['id']}/trips", json=body, headers=ws.headers())
    assert r.status_code == 201, r.text
    return dict(r.json())


def generate(client: httpx.AsyncClient, ws: Workspace, *ids: str) -> Any:
    body = {"kind_code": KIND, "record_ids": list(ids)}
    return client.post(GENERATE, json=body, headers=ws.headers())


async def stored(ws: Workspace, storage: FakeStorage, document_id: str) -> bytes:
    [(key,)] = await rows(
        ws, "SELECT storage_key FROM documents WHERE id = :id", id=uuid.UUID(document_id)
    )
    return storage.objects[f"tenants/{ws.tenant_id}/{key}"][0]


async def chosen_trips(ws: Workspace, *shipment_ids: str) -> dict[uuid.UUID, uuid.UUID]:
    async with tenant_session(ctx(ws), ws.sessions) as s:
        found = await GovFileRepository(s).inland_trips([uuid.UUID(i) for i in shipment_ids])
    return {sid: trip.id for sid, trip in found.items()}


# ---------------------------------------------------------------- AC3


async def test_ac3_pre_carriage_trip_used(
    client: httpx.AsyncClient, ws: Workspace, storage: FakeStorage
) -> None:
    await company(client, ws)
    inv, shp = await export_invoice(client, ws)
    early = await add_trip(client, ws, shp, "pre_carriage", to_postal_code="370001")
    # `created_at` is the database's own clock, so each request is later than the one before.
    pre = await add_trip(client, ws, shp, "pre_carriage", **PORT)
    await add_trip(client, ws, shp, "on_carriage", to_region="DE-NW", to_postal_code="50667")

    # Export: the latest pre-carriage trip, though an on-carriage trip came after it.
    assert await chosen_trips(ws, shp["id"]) == {uuid.UUID(shp["id"]): uuid.UUID(pre["id"])}
    # A later pre-carriage trip that is cancelled isn't chosen.
    dropped = await add_trip(client, ws, shp, "pre_carriage", **{**PORT, "distance_km": 9})
    r = await client.patch(
        f"{API}/shipments/{shp['id']}/trips/{dropped['id']}",
        json={"status": "cancelled", "notes": "Truck not available (synthetic)"},
        headers={**ws.headers(), "If-Match": f'W/"{dropped["version"]}"'},
    )
    assert r.status_code == 200, r.text
    assert r.json()["status"] == "cancelled"
    assert await chosen_trips(ws, shp["id"]) == {uuid.UUID(shp["id"]): uuid.UUID(pre["id"])}
    run = ok(await generate(client, ws, inv["id"]), 201)
    [bill] = json.loads(await stored(ws, storage, run["document_id"]), parse_float=Decimal)[
        "billLists"
    ]
    assert (bill["toPincode"], bill["actualToStateCode"], bill["transDistance"]) == (
        370421,
        24,
        312,
    )
    assert bill["vehicleNo"] == "GJ06AB1234"
    assert bill["transporterName"] == "Synthetic Roadways"

    # Import: #339's choice (the shipment's first trip), whatever its leg.
    _, imp = await export_invoice(client, ws)
    first = await add_trip(client, ws, imp, "on_carriage")
    await add_trip(client, ws, imp, "pre_carriage", **PORT)
    async with tenant_session(ctx(ws), ws.sessions) as s:
        await s.execute(
            text("UPDATE shipments SET trade_direction = 'import' WHERE id = :id"),
            {"id": uuid.UUID(imp["id"])},
        )
    assert await chosen_trips(ws, imp["id"]) == {uuid.UUID(imp["id"]): uuid.UUID(first["id"])}
    # An export shipment with no pre-carriage trip keeps #339's choice too.
    _, only_on = await export_invoice(client, ws)
    on = await add_trip(client, ws, only_on, "on_carriage")
    both = await chosen_trips(ws, shp["id"], only_on["id"])
    assert both == {
        uuid.UUID(shp["id"]): uuid.UUID(pre["id"]),
        uuid.UUID(only_on["id"]): uuid.UUID(on["id"]),
    }
    assert early["id"] != pre["id"]


# ---------------------------------------------------------------- AC5, AC6


async def test_ac5_generate_via_api(
    client: httpx.AsyncClient, ws: Workspace, storage: FakeStorage
) -> None:
    await company(client, ws)

    # No pre-carriage trip: 422 naming the trip's destination fields.
    bare, _ = await export_invoice(client, ws)
    r = await generate(client, ws, bare["id"])
    assert r.status_code == 422, r.text
    body = r.json()
    assert body["details"]["code"] == "gov_file_inputs_incomplete"
    [record] = body["details"]["records"]
    assert record["record_id"] == bare["id"]
    assert record["record_ref"] == bare["ref"]
    assert "transport.to_postal_code" in record["missing"]
    assert "transport.to_region" in record["missing"]

    # A trip abroad: the pack's own check, with its exact message.
    abroad, shp = await export_invoice(client, ws)
    await add_trip(client, ws, shp, "pre_carriage", **{**PORT, "to_region": "DE-NW"})
    r = await generate(client, ws, abroad["id"])
    assert r.status_code == 422, r.text
    [record] = r.json()["details"]["records"]
    assert record["message"] == (
        "The trip's destination state DE-NW isn't an Indian state or union territory."
    )

    # Complete: 201 with a stored file.
    inv, shp = await export_invoice(client, ws)
    await add_trip(client, ws, shp, "pre_carriage", **PORT)
    run = ok(await generate(client, ws, inv["id"]), 201)
    assert (run["kind_code"], run["pack"], run["row_count"]) == (KIND, "IN", 1)
    assert run["download_url"]
    data = json.loads(await stored(ws, storage, run["document_id"]), parse_float=Decimal)
    assert data["version"] == "1.0.0621"
    [bill] = data["billLists"]
    assert (bill["supplyType"], bill["subSupplyType"], bill["docType"]) == ("O", 3, "INV")
    assert (bill["docNo"], bill["fromGstin"], bill["toGstin"]) == (inv["ref"], GSTIN, "URP")
    assert (bill["fromStateCode"], bill["toStateCode"]) == (int(GSTIN[:2]), 99)
    # 12,450.00 USD x 84 (the booked rate) = 10,45,800.00 INR, IGST 0 under LUT.
    assert bill["totalValue"] == Decimal("1045800")
    assert bill["igstValue"] == 0
    assert bill["itemList"][0]["qtyUnit"] == "KGS"

    r = await client.get(KINDS, params={"record_type": "invoice"}, headers=ws.headers())
    assert r.status_code == 200, r.text
    kinds = {k["code"]: k for k in r.json()}
    assert (kinds[KIND]["status"], kinds[KIND]["direction"]) == ("to_verify", "export_file")
