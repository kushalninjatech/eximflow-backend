"""Generated documents read company setup (ADR 0078): seller profile and registrations, the
default bank account of the document's currency, the logo/letterhead and the signatory."""

from __future__ import annotations

import httpx

from app.core.constants import Role
from tests.access_support import IEC, IN_ACCOUNT, IN_SWIFT, jpeg, png
from tests.integration.compose.support import GENERATED, generate, world
from tests.integration.conftest import Workspace

API = "/api/v1"


async def html(client: httpx.AsyncClient, ws: Workspace, generated_id: str) -> str:
    r = await client.get(f"{GENERATED}/{generated_id}/html", headers=ws.headers())
    assert r.status_code == 200, r.text
    return r.text


async def test_pi_prints_company_profile_bank_logo_and_signatory(
    client: httpx.AsyncClient, ws: Workspace
) -> None:
    w = await world(client, ws)
    finance_headers = await ws.add_member(Role.FINANCE, name="Asha Finance")
    members = (await client.get(f"{API}/workspace/members", headers=ws.headers())).json()
    finance = next(m for m in members if m["role"] == "finance")
    await client.put(
        f"{API}/me/signature", files={"file": ("s.png", png(220, 70), "image/png")},
        headers=finance_headers,
    )  # fmt: skip
    r = await client.patch(
        f"{API}/workspace",
        json={
            "legal_name": "Synthetic Exports Private Limited",
            "registered_address": {"line1": "Plot 12, GIDC Estate", "city": "Vapi",
                                   "postal_code": "396195", "country": "IN"},
            "signatories": [{"name": "Asha Rao", "designation": "Director", "is_default": True,
                             "membership_id": finance["membership_id"]}],
        },
        headers=ws.headers(),
    )  # fmt: skip
    assert r.status_code == 200, r.text
    assert (
        await client.post(f"{API}/registrations", json={"type_code": "IEC", "number": IEC},
                          headers=ws.headers())
    ).status_code == 201  # fmt: skip
    account = await client.post(
        f"{API}/bank-accounts",
        json={"label": "USD EEFC", "kind": "eefc", "currency": "USD", "country": "IN",
              "account_holder": "Synthetic Exports Pvt Ltd", "bank_name": "Synthetic Bank Ltd",
              "account_number": IN_ACCOUNT, "swift_bic": IN_SWIFT, "ad_code": "01234567890123"},
        headers=ws.headers(),
    )  # fmt: skip
    assert account.status_code == 201, account.text
    logo = await client.put(
        f"{API}/workspace/logo", files={"file": ("l.png", png(240, 80), "image/png")},
        headers=ws.headers(),
    )  # fmt: skip
    assert logo.status_code == 200

    pi = await html(
        client, ws, (await generate(client, ws, "PI", sales_order_id=w.sales_order["id"]))["id"]
    )
    assert "Synthetic Exports Private Limited" in pi
    assert "Plot 12, GIDC Estate" in pi
    assert f"IEC: {IEC}" in pi
    assert "Bank details for payment" in pi
    assert IN_ACCOUNT in pi
    assert IN_SWIFT in pi
    assert "01234567890123" in pi
    assert "data:image/png;base64," in pi  # logo and signature
    assert "Asha Rao, Director" in pi

    # A letterhead image replaces the logo header.
    await client.put(
        f"{API}/workspace/letterhead", files={"file": ("h.jpg", jpeg(1200, 200), "image/jpeg")},
        headers=ws.headers(),
    )  # fmt: skip
    again = await html(
        client, ws, (await generate(client, ws, "PI", sales_order_id=w.sales_order["id"]))["id"]
    )
    assert 'class="letterhead-image"' in again
    assert "data:image/jpeg;base64," in again


async def test_without_a_default_account_no_bank_block_prints(
    client: httpx.AsyncClient, ws: Workspace
) -> None:
    w = await world(client, ws)
    pi = await html(
        client, ws, (await generate(client, ws, "PI", sales_order_id=w.sales_order["id"]))["id"]
    )
    assert "Bank details for payment" not in pi
    assert "Authorised signatory" in pi
