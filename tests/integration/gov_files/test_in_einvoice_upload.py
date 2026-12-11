"""India IRP e-invoice upload file (#677) through #339's API with the real IN pack (no patching
of the pack): an export invoice under LUT becomes the stored JSON `build_einvoice` writes for the
same inputs; incomplete invoices answer 422; isolation and permission hold.

Synthetic data only: the seller GSTIN is `tests.access_support.GSTIN` (state 27, synthetic PAN),
names and addresses are invented. The file format is cited in `app/packs/in_/gov_files.py`."""

from __future__ import annotations

import json
import uuid
from collections.abc import Iterator
from datetime import date
from decimal import Decimal
from typing import Any

import httpx
import pytest
from fastapi import FastAPI

from app.api.deps import get_object_storage
from app.clients.storage.fake import FakeStorage
from app.core import clock
from app.core.constants import Role
from app.packs.gov_files import (
    GovFileAddress,
    GovFileInput,
    GovFileLine,
    GovFileParty,
    GovFileRecordType,
    GovFileTaxId,
)
from app.packs.in_.gov_files import build_einvoice
from tests.access_support import GSTIN
from tests.integration.conftest import Workspace, WorkspaceFactory
from tests.integration.payments.money_support import rows
from tests.integration.payments.support import API, FX, NOW, SO, invoice, ok, post

GENERATE = f"{API}/gov-files/generate"
KINDS = f"{API}/gov-files/kinds"
KIND = "IN_EINVOICE_JSON"
HS = "29141100"
DESCRIPTION = "Acetone 99.5% min, 160 kg drums"
SELLER_NAME = "Synthetic Solvents Private Limited"
SELLER_ADDRESS = {
    "line1": "Plot 7, MIDC Bhosari",
    "city": "Pune",
    "postal_code": "411026",
    "country": "IN",
}
BUYER_ADDRESS = {
    "kind": "billing",
    "line1": "Industriestrasse 1",
    "city": "Koeln",
    "postal_code": "50667",
    "country": "DE",
    "is_default": True,
}


@pytest.fixture(autouse=True)
def frozen() -> Iterator[None]:
    with clock.frozen_at(NOW):
        yield


@pytest.fixture
def storage() -> FakeStorage:
    return FakeStorage()


@pytest.fixture
def app(app: FastAPI, storage: FakeStorage) -> FastAPI:
    """Stored files land in a fake store the test can read back."""
    app.dependency_overrides[get_object_storage] = lambda: storage
    return app


# ---------------------------------------------------------------- builders


async def company(client: httpx.AsyncClient, ws: Workspace) -> None:
    """The workspace's Indian entity: legal name, registered address and a printed GSTIN."""
    body = {"legal_name": SELLER_NAME, "registered_address": SELLER_ADDRESS}
    ok(await client.patch(f"{API}/workspace", json=body, headers=ws.headers()))
    r = await client.post(
        f"{API}/registrations",
        json={"type_code": "GSTIN", "number": GSTIN, "print_on_documents": True},
        headers=ws.headers(),
    )
    assert r.status_code == 201, r.text
    rate = {"base": "USD", "quote": "INR", "rate_date": "2026-12-01", "rate": "84.00"}
    await post(client, FX, rate, ws.headers())


async def an_invoice(
    client: httpx.AsyncClient,
    ws: Workspace,
    *,
    hs_code: str | None = HS,
    rate: str | None = "18",
) -> tuple[dict[str, Any], str]:
    """An issued USD invoice under EXPORT_LUT to a German buyer; also the buyer's name."""
    name = f"Rhein Chemie Synthetic GmbH {uuid.uuid4().hex[:6]}"
    customer = await post(
        client,
        f"{API}/parties",
        {"legal_name": name, "roles": ["customer"], "country": "DE", "payment_terms_days": 30},
        ws.headers(),
    )
    await post(client, f"{API}/parties/{customer['id']}/addresses", BUYER_ADDRESS, ws.headers())
    product: dict[str, Any] = {
        "sku": f"ACE-{uuid.uuid4().hex[:6]}",
        "name": "Acetone (synthetic)",
        "category": "chemicals",
        "unit": "KGM",
    }
    if hs_code is not None:
        product["hs_code"] = hs_code
    made = await post(client, f"{API}/products", product, ws.headers())
    so_line: dict[str, Any] = {
        "product_id": made["id"],
        "description": DESCRIPTION,
        "quantity": "1000",
        "unit": "KGM",
        "unit_price": "12.4500",
    }
    if rate is not None:
        so_line["tax_rate_pct"] = rate
    so = await post(
        client,
        SO,
        {
            "customer_id": customer["id"],
            "currency": "USD",
            "incoterm": "FOB",
            "incoterm_place": "Nhava Sheva",
            "customer_po_number": f"PO-{uuid.uuid4().hex[:5].upper()}",
            "lines": [so_line],
        },
        ws.headers(),
    )
    so = await post(client, f"{SO}/{so['id']}/issue-proforma", {}, ws.headers(), code=200)
    so = await post(
        client, f"{SO}/{so['id']}/transitions", {"to": "confirmed"}, ws.headers(), code=200
    )
    inv = await invoice(client, ws, so["id"])
    assert inv["tax_treatment_code"] == "EXPORT_LUT"
    return inv, name


async def expected_input(ws: Workspace, inv: dict[str, Any], buyer: str) -> GovFileInput:
    """The inputs the core should hand the pack, from what the test created."""
    [(fx_rate, fx_base)] = await rows(
        ws,
        "SELECT booked_fx_rate, booked_base_currency FROM invoices WHERE id = :id",
        id=uuid.UUID(inv["id"]),
    )
    assert (fx_rate, fx_base) == (Decimal("84"), "INR")
    return GovFileInput(
        record_id=uuid.UUID(inv["id"]),
        record_type=GovFileRecordType.INVOICE,
        ref=inv["ref"],
        issue_date=date.fromisoformat(inv["issue_date"]),
        currency="USD",
        total_amount=Decimal(inv["total_amount"]),
        trade_direction="export",
        tax_treatment_code="EXPORT_LUT",
        buyer_reference=None,
        seller=GovFileParty(
            name=SELLER_NAME,
            country="IN",
            address=GovFileAddress(**SELLER_ADDRESS),
            tax_ids=(GovFileTaxId(type="GSTIN", value=GSTIN),),
        ),
        buyer=GovFileParty(
            name=buyer,
            country="DE",
            address=GovFileAddress(
                line1="Industriestrasse 1", city="Koeln", postal_code="50667", country="DE"
            ),
        ),
        lines=(
            GovFileLine(
                position=1,
                description=DESCRIPTION,
                hs_code=HS,
                quantity=Decimal("1000"),
                unit="KGM",
                unit_value=Decimal("12.45"),
                amount=Decimal("12450"),
                currency="USD",
                tax_rate_pct=Decimal("18"),
            ),
        ),
        declaration=None,
        transport=None,
        entity_country="IN",
        fx_rate=fx_rate,
        fx_base_currency=fx_base,
    )


async def stored(ws: Workspace, storage: FakeStorage, document_id: str) -> bytes:
    [(key,)] = await rows(
        ws, "SELECT storage_key FROM documents WHERE id = :id", id=uuid.UUID(document_id)
    )
    return storage.objects[f"tenants/{ws.tenant_id}/{key}"][0]


def generate(client: httpx.AsyncClient, headers: dict[str, str], *ids: str) -> Any:
    body = {"kind_code": KIND, "record_ids": list(ids)}
    return client.post(GENERATE, json=body, headers=headers)


# ---------------------------------------------------------------- AC3, AC4


async def test_ac4_generate_real_pack(
    client: httpx.AsyncClient, ws: Workspace, storage: FakeStorage
) -> None:
    await company(client, ws)
    inv, buyer = await an_invoice(client, ws)
    run = ok(await generate(client, ws.headers(), inv["id"]), 201)
    assert (run["kind_code"], run["pack"], run["row_count"]) == (KIND, "IN", 1)
    assert run["download_url"]

    data = await stored(ws, storage, run["document_id"])
    expected = build_einvoice((await expected_input(ws, inv, buyer),), NOW.date())
    assert data == expected
    [doc] = json.loads(data, parse_float=Decimal)
    assert doc["TranDtls"] == {"TaxSch": "GST", "SupTyp": "EXPWOP"}
    assert doc["SellerDtls"]["Gstin"] == GSTIN
    assert doc["BuyerDtls"]["Gstin"] == "URP"
    # 12,450.00 USD x 84 = 10,45,800.00 INR, IGST 0 under LUT.
    assert doc["ValDtls"]["AssVal"] == Decimal("1045800")
    assert doc["ValDtls"]["IgstVal"] == 0
    assert doc["ValDtls"]["TotInvValFc"] == 12450
    assert doc["ItemList"][0]["GstRt"] == 18

    r = await client.get(KINDS, params={"record_type": "invoice"}, headers=ws.headers())
    assert r.status_code == 200, r.text
    listed: list[dict[str, Any]] = r.json()
    kinds = {k["code"]: k for k in listed}
    assert (kinds[KIND]["status"], kinds[KIND]["direction"]) == ("to_verify", "export_file")


async def test_ac3_incomplete_via_api(client: httpx.AsyncClient, ws: Workspace) -> None:
    await company(client, ws)
    no_hs, _ = await an_invoice(client, ws, hs_code=None)
    no_rate, _ = await an_invoice(client, ws, rate=None)
    r = await generate(client, ws.headers(), no_hs["id"], no_rate["id"])
    assert r.status_code == 422, r.text
    body = r.json()
    assert body["details"]["code"] == "gov_file_inputs_incomplete"
    found = {x["record_id"]: x for x in body["details"]["records"]}
    assert "lines[].hs_code" in found[no_hs["id"]]["missing"]
    assert found[no_rate["id"]]["missing"] == ["lines[].tax_rate_pct"]
    assert found[no_rate["id"]]["record_ref"] == no_rate["ref"]


async def test_ac4_isolation_and_permission(
    client: httpx.AsyncClient, ws: Workspace, make_workspace: WorkspaceFactory
) -> None:
    await company(client, ws)
    inv, _ = await an_invoice(client, ws)
    sales = await ws.add_member(Role.SALES)  # trade:write, no finance:write
    assert (await generate(client, sales, inv["id"])).status_code == 403
    viewer = await ws.add_member(Role.VIEWER)
    assert (await generate(client, viewer, inv["id"])).status_code == 403
    finance = await ws.add_member(Role.FINANCE)
    ok(await generate(client, finance, inv["id"]), 201)

    other = await make_workspace()
    await company(client, other)
    theirs, _ = await an_invoice(client, other)
    assert (await generate(client, ws.headers(), theirs["id"])).status_code == 404
