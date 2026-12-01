"""`POST /dev/workspaces` (ADR 0120 §5): fresh, isolated workspaces with every role's tokens for
parallel end-to-end suites. The production lock-out is tested hermetically
(`tests/api/test_dev_workspaces.py`)."""

from __future__ import annotations

from typing import Any

import httpx
import pytest
from fastapi import FastAPI

from app.api.deps import get_app_settings
from app.core.config import get_settings

URL = "/api/v1/dev/workspaces"
API = "/api/v1"

pytestmark = pytest.mark.asyncio


def bearer(token: str) -> dict[str, str]:
    return {"Authorization": f"Bearer {token}"}


async def create(client: httpx.AsyncClient, **body: Any) -> dict[str, Any]:
    r = await client.post(URL, json=body)
    assert r.status_code == 201, r.text
    return dict(r.json())


async def test_empty_workspace_has_every_role_with_working_tokens(
    client: httpx.AsyncClient,
) -> None:
    ws = await create(client)
    assert ws["seed"] == "empty"
    assert (ws["country"], ws["base_currency"]) == ("IN", "INR")
    roles = [u["role"] for u in ws["users"]]
    assert roles == ["owner", "admin", "sales", "operations", "purchasing", "finance", "viewer"]
    for user in ws["users"]:
        me = await client.get(f"{API}/me", headers=bearer(user["token"]))
        assert me.status_code == 200, me.text
        assert me.json()["role"] == user["role"]
        assert me.json()["tenant"]["id"] == ws["tenant_id"]
        assert user["email"].endswith(".example")
    owner = ws["users"][0]
    assert owner["token_mfa"] == owner["token"] + ":mfa"
    sec = await client.get(f"{API}/workspace/security", headers=bearer(owner["token_mfa"]))
    assert sec.json()["session_two_factor"] is True
    parties = await client.get(f"{API}/parties", headers=bearer(owner["token"]))
    assert parties.json()["items"] == []


async def test_workspaces_never_share_data(client: httpx.AsyncClient) -> None:
    a, b = await create(client), await create(client)
    assert a["tenant_id"] != b["tenant_id"]
    assert a["org"] != b["org"]
    a_owner, b_owner = a["users"][0]["token"], b["users"][0]["token"]
    r = await client.post(
        f"{API}/parties",
        json={"legal_name": "Only In A Synthetic", "roles": ["customer"], "country": "DE"},
        headers=bearer(a_owner),
    )
    assert r.status_code == 201
    assert (await client.get(f"{API}/parties", headers=bearer(b_owner))).json()["items"] == []
    pid = r.json()["id"]
    assert (await client.get(f"{API}/parties/{pid}", headers=bearer(b_owner))).status_code == 404
    # A token of one workspace with the other's org is refused.
    crossed = a_owner.replace(a["org"], b["org"])
    assert (await client.get(f"{API}/me", headers=bearer(crossed))).status_code == 403


async def test_demo_seed_brings_master_data_and_rules(client: httpx.AsyncClient) -> None:
    ws = await create(client, seed="demo", country="DE", name="Synthetic Demo GmbH")
    assert (ws["country"], ws["base_currency"], ws["name"]) == ("DE", "EUR", "Synthetic Demo GmbH")
    assert ws["counts"]["parties"] > 5
    assert ws["counts"]["products"] > 3
    assert ws["counts"]["rule_packs"] >= 1
    owner = bearer(ws["users"][0]["token"])
    parties = (await client.get(f"{API}/parties", params={"limit": 200}, headers=owner)).json()
    assert len(parties["items"]) == ws["counts"]["parties"]
    onboarding = (await client.get(f"{API}/onboarding", headers=owner)).json()
    states = {s["key"]: s["state"] for s in onboarding["steps"]}
    assert states["data_import"] == "done"
    assert states["trade_lanes"] == "done"
    assert states["team"] == "done"


async def test_sign_up_screening_applies(client: httpx.AsyncClient) -> None:
    r = await client.post(URL, json={"country": "IR"})
    assert r.status_code == 403
    assert r.json()["details"]["code"] == "jurisdiction_restricted"


async def test_unknown_seed_is_422(client: httpx.AsyncClient) -> None:
    assert (await client.post(URL, json={"seed": "everything"})).status_code == 422


async def test_hidden_when_auth_is_not_fake(app: FastAPI, client: httpx.AsyncClient) -> None:
    clerk = get_settings().model_copy(update={"auth_provider": "clerk"})
    app.dependency_overrides[get_app_settings] = lambda: clerk
    r = await client.post(URL, json={})
    assert r.status_code == 404
