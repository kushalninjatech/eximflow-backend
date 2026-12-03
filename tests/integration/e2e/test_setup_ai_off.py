"""C0 workspace setup accepted end to end over HTTP with AI switched off (SCOPE_OF_WORK §8, ADRs
0119-0120), synthetic data only:

a new workspace -> the owner requires two-factor sign-in -> walks onboarding: company details,
a GSTIN registration, the bank account, a colleague invited, parties with tax ids checked by each
party's country pack (an invalid GSTIN refused with a field error, the id of a party from a country
without a pack kept unverified), a product, the starter document rules, channels skipped ->
onboarding finished. No model is ever called; another workspace sees none of it.
"""

from __future__ import annotations

import uuid
from typing import Any

import httpx
import pytest
from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncEngine

from tests.access_support import DE_VAT, GSTIN
from tests.integration.access.test_bank_accounts import company_account
from tests.integration.conftest import Workspace
from tests.packs.no_pack import country_without_a_pack

API = "/api/v1"
pytestmark = pytest.mark.asyncio


async def ok(r: httpx.Response, status: int = 200) -> Any:
    assert r.status_code == status, r.text
    return r.json()


async def test_workspace_setup_by_hand_with_ai_off(
    client: httpx.AsyncClient, ws: Workspace, other_ws: Workspace, owner_engine: AsyncEngine
) -> None:
    plain = ws.headers()
    h = {"Authorization": plain["Authorization"] + ":mfa"}
    await ok(await client.put(f"{API}/ai/features/all", json={"enabled": False}, headers=plain))

    # Security first: two-factor sign-in for everyone; plain sessions are refused from now on.
    security = {"require_two_factor": True}
    await ok(await client.put(f"{API}/workspace/security", json=security, headers=h))
    refused = await client.get(f"{API}/onboarding", headers=plain)
    assert refused.status_code == 403
    assert refused.json()["details"]["code"] == "two_factor_required"

    progress = await ok(await client.get(f"{API}/onboarding", headers=h))
    assert progress["next_step"] == "company"

    # ONB-01 company details and registrations.
    address = {"line1": "1 Synthetic Road", "city": "Mumbai", "country": "IN"}
    profile = {"legal_name": "Synthetic Exports Pvt Ltd", "registered_address": address}
    await ok(await client.patch(f"{API}/workspace", json=profile, headers=h))
    await ok(await client.post(f"{API}/onboarding/steps/company/complete", headers=h))
    await ok(
        await client.post(
            f"{API}/registrations", json={"type_code": "GSTIN", "number": GSTIN}, headers=h
        ),
        201,
    )
    # ONB-02 bank, ONB-03 team.
    await ok(await client.post(f"{API}/bank-accounts", json=company_account(), headers=h), 201)
    await ok(
        await client.post(
            f"{API}/workspace/invitations",
            json={"email": f"ops-{uuid.uuid4().hex[:6]}@example.test", "role": "operations"},
            headers=h,
        ),
        201,
    )
    # ONB-04 data, by hand: tax ids checked by each party's own country pack.
    refused = await client.post(
        f"{API}/parties",
        json={
            "legal_name": "Gujarat Synthetic Solvents",
            "roles": ["supplier"],
            "country": "IN",
            "tax_ids": [{"type": "GSTIN", "value": "27AAPFU0939F1ZX"}],
        },
        headers=h,
    )
    assert refused.status_code == 422
    assert refused.json()["errors"][0]["loc"] == ["body", "tax_ids", 0, "value"]
    buyer = await ok(
        await client.post(
            f"{API}/parties",
            json={
                "legal_name": "Rhein Synthetic GmbH",
                "roles": ["customer"],
                "country": "DE",
                "tax_ids": [{"type": "VAT", "value": DE_VAT}],
            },
            headers=h,
        ),
        201,
    )
    assert buyer["tax_ids"][0]["status"] == "verified"
    elsewhere = await ok(
        await client.post(
            f"{API}/parties",
            json={
                "legal_name": "Elsewhere Synthetic Trading",
                "roles": ["customer"],
                "country": country_without_a_pack(),
                "tax_ids": [{"type": "TIN", "value": "12.345.678/0001-95"}],
            },
            headers=h,
        ),
        201,
    )
    assert elsewhere["tax_ids"][0]["status"] == "unverified"
    await ok(
        await client.post(
            f"{API}/products",
            json={"sku": f"SYN-{uuid.uuid4().hex[:6]}", "name": "Synthetic resin", "unit": "KGM"},
            headers=h,
        ),
        201,
    )
    # ONB-06 trade lanes; ONB-05 channels skipped (optional).
    await ok(await client.post(f"{API}/rule-packs/install-starter", headers=h))
    done = await ok(await client.post(f"{API}/onboarding/steps/channels/skip", headers=h))
    assert done["finished"] is True
    assert (done["done"], done["skipped"]) == (6, 1)

    # Isolation: the other workspace is untouched.
    other = await ok(await client.get(f"{API}/onboarding", headers=other_ws.headers()))
    assert other["next_step"] == "company"
    assert (await client.get(f"{API}/parties", headers=other_ws.headers())).json()["items"] == []

    # No model was called for any of it.
    async with owner_engine.connect() as conn:
        await conn.execute(
            text("SELECT set_config('app.tenant_id', :t, true)"), {"t": str(ws.tenant_id)}
        )
        runs = (await conn.execute(text("SELECT count(*) FROM ai_runs"))).scalar_one()
    assert runs == 0
