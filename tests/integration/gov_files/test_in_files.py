"""India government files through #339's API with the real IN pack (#340, no patching): the IRP's
signed JSON is read back onto the invoice, and the kind is listed. Synthetic data only; the
response is shaped like https://einvoice1.gst.gov.in/Documents/SampleJson.json (read 2026-12-09).

`IN_EINVOICE_JSON` (the upload file) isn't declared: the IRP schema makes each item's GST rate
mandatory and EximFlow holds none (see `app/packs/in_/gov_files.py`)."""

from __future__ import annotations

import base64
import json
import uuid
from collections.abc import Iterator
from typing import Any

import httpx
import pytest

from app.core import clock
from app.packs.registry import get_pack
from tests.integration.conftest import Workspace
from tests.integration.payments.support import API, INVOICES, NOW, SO, invoice, ok, post

KINDS = f"{API}/gov-files/kinds"
IMPORT = f"{API}/gov-files/import"
HS = "29141100"


@pytest.fixture(autouse=True)
def frozen() -> Iterator[None]:
    with clock.frozen_at(NOW):
        yield


def irn(seed: str) -> str:
    return (uuid.uuid5(uuid.NAMESPACE_URL, seed).hex * 2)[:64]


def _b64(raw: bytes) -> str:
    return base64.urlsafe_b64encode(raw).decode().rstrip("=")


def jwt(data: dict[str, Any]) -> str:
    head = {"alg": "RS256", "kid": "SYNTHETIC", "typ": "JWT"}
    body = {"data": json.dumps(data), "iss": "NIC"}
    return ".".join(
        [_b64(json.dumps(head).encode()), _b64(json.dumps(body).encode()), _b64(b"synthetic")]
    )


def signed_result(number: str, reference: str) -> dict[str, Any]:
    """One IRP result, as in SampleJson.json."""
    return {
        "AckNo": 112610000000098,
        "AckDt": "2026-12-09 11:05:00",
        "Irn": reference,
        "SignedInvoice": jwt({"Irn": reference, "DocDtls": {"Typ": "INV", "No": number}}),
        "SignedQRCode": jwt({"DocNo": number, "Irn": reference}),
        "Status": "ACT",
        "EwbNo": None,
        "EwbDt": None,
        "EwbValidTill": None,
    }


# Copied from tests/integration/gov_files/test_gov_files_api.py (that module patches get_pack).
async def an_invoice(client: httpx.AsyncClient, ws: Workspace) -> dict[str, Any]:
    customer = await post(
        client,
        f"{API}/parties",
        {
            "legal_name": f"Rhein Chemie Synthetic GmbH {uuid.uuid4().hex[:6]}",
            "roles": ["customer"],
            "country": "DE",
            "payment_terms_days": 30,
        },
        ws.headers(),
    )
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
            "incoterm_place": "Nhava Sheva",
            "customer_po_number": f"PO-{uuid.uuid4().hex[:5].upper()}",
            "lines": [
                {
                    "product_id": product["id"],
                    "description": "Acetone 99.5% min, 160 kg drums",
                    "quantity": "1000",
                    "unit": "KGM",
                    "unit_price": "12.4500",
                }
            ],
        },
        ws.headers(),
    )
    so = await post(client, f"{SO}/{so['id']}/issue-proforma", {}, ws.headers(), code=200)
    so = await post(
        client, f"{SO}/{so['id']}/transitions", {"to": "confirmed"}, ws.headers(), code=200
    )
    return await invoice(client, ws, so["id"])


def upload(client: httpx.AsyncClient, ws: Workspace, data: bytes) -> Any:
    return client.post(
        IMPORT,
        data={"kind_code": "IN_EINVOICE_RESPONSE"},
        files={"file": ("irp-signed.json", data, "application/octet-stream")},
        headers=ws.headers(),
    )


async def test_ac3_response_applied(client: httpx.AsyncClient, ws: Workspace) -> None:
    inv = await an_invoice(client, ws)
    reference = irn(f"in-files-{inv['id']}")
    refused = {"Irn": None, "ErrorDetails": [{"ErrorCode": "2150", "ErrorMessage": "Duplicate"}]}
    data = json.dumps([signed_result(inv["ref"], reference), refused]).encode()

    run = ok(await upload(client, ws, data))
    assert [(r["line"], r["outcome"]) for r in run["rows"]] == [(1, "applied"), (2, "invalid")]
    assert run["rows"][0]["record_id"] == inv["id"]
    assert "Duplicate" in run["rows"][1]["message"]
    got = ok(await client.get(f"{INVOICES}/{inv['id']}", headers=ws.headers()))
    assert (got["e_invoice_scheme"], got["e_invoice_reference"]) == ("IRN", reference)
    assert got["e_invoice_qr"] == signed_result(inv["ref"], reference)["SignedQRCode"]

    again = ok(await upload(client, ws, data))
    assert again["rows"][0]["outcome"] == "already_recorded"

    garbage = await upload(client, ws, b'{"results": []}')
    assert garbage.status_code == 422, garbage.text
    assert garbage.json()["details"]["code"] == "gov_file_unreadable"


async def test_ac4_kinds_listed(client: httpx.AsyncClient, ws: Workspace) -> None:
    r = await client.get(KINDS, params={"record_type": "invoice"}, headers=ws.headers())
    assert r.status_code == 200, r.text
    kinds = {k["code"]: k for k in r.json()}
    assert "IN_EINVOICE_RESPONSE" in kinds
    kind = kinds["IN_EINVOICE_RESPONSE"]
    assert (kind["pack"], kind["status"], kind["direction"]) == (
        "IN",
        "to_verify",
        "import_response",
    )
    assert get_pack("IN").gov_file_kind("IN_EINVOICE_RESPONSE") is not None
