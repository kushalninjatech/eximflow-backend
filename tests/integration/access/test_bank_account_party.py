"""#883: the bank party behind a company bank account (SET-04). A `finance:write` member sets it
on create or PATCH (a live party with role `bank`), reads return it, the audit shows the change,
`null` clears it; 422 `bank_party_role` / `bank_party_not_found`; another workspace's party is
"not found"; roles without `finance:write` get 403."""

from __future__ import annotations

import uuid
from typing import Any

import httpx
import pytest

from app.core.constants import Role
from tests.integration.access.conftest import API, add_member, if_match
from tests.integration.access.test_bank_accounts import BANK, company_account
from tests.integration.conftest import Workspace

PARTIES = f"{API}/parties"


async def a_party(
    client: httpx.AsyncClient, ws: Workspace, roles: list[str], name: str = "Synthetic Bank"
) -> dict[str, Any]:
    r = await client.post(
        PARTIES,
        json={"legal_name": f"{name} {uuid.uuid4().hex[:6]}", "roles": roles, "country": "IN"},
        headers=ws.headers(),
    )
    assert r.status_code == 201, r.text
    data: dict[str, Any] = r.json()
    return data


async def test_set_and_clear_bank_party(client: httpx.AsyncClient, ws: Workspace) -> None:
    bank = await a_party(client, ws, ["bank"])
    other = await a_party(client, ws, ["bank", "supplier"], name="Synthetic Second Bank")
    r = await client.post(
        BANK, json=company_account(bank_party_id=bank["id"]), headers=ws.headers()
    )
    assert r.status_code == 201, r.text
    acc = r.json()
    assert acc["bank_party_id"] == bank["id"]
    seen = (await client.get(f"{BANK}/{acc['id']}", headers=ws.headers())).json()
    assert seen["bank_party_id"] == bank["id"]
    listed = (await client.get(BANK, headers=ws.headers())).json()["items"]
    assert [a["bank_party_id"] for a in listed if a["id"] == acc["id"]] == [bank["id"]]

    # Change it (a finance member), then clear it with an explicit null.
    finance = await add_member(client, ws, Role.FINANCE)
    r = await client.patch(
        f"{BANK}/{acc['id']}",
        json={"bank_party_id": other["id"]},
        headers=if_match(finance.headers, acc["version"]),
    )
    assert r.status_code == 200, r.text
    changed = r.json()
    assert changed["bank_party_id"] == other["id"]
    r = await client.patch(
        f"{BANK}/{acc['id']}",
        json={"bank_party_id": None},
        headers=if_match(ws.headers(), changed["version"]),
    )
    assert r.status_code == 200, r.text
    assert r.json()["bank_party_id"] is None
    # A PATCH without the field keeps it.
    r = await client.patch(
        f"{BANK}/{acc['id']}",
        json={"bank_party_id": bank["id"]},
        headers=if_match(ws.headers(), r.json()["version"]),
    )
    r = await client.patch(
        f"{BANK}/{acc['id']}",
        json={"label": "USD EEFC (main)"},
        headers=if_match(ws.headers(), r.json()["version"]),
    )
    assert r.json()["bank_party_id"] == bank["id"]

    # The audit shows from/to of every change.
    audit = (
        await client.get(
            f"{API}/audit",
            params={"subject_type": "company_bank_account", "subject_id": acc["id"]},
            headers=ws.headers(),
        )
    ).json()["items"]
    diffs = [
        e["changes"]["bank_party_id"] for e in audit if "bank_party_id" in (e["changes"] or {})
    ]
    assert {"from": bank["id"], "to": other["id"]} in diffs
    assert {"from": other["id"], "to": None} in diffs
    assert {"from": None, "to": bank["id"]} in diffs


@pytest.mark.parametrize("code", ["bank_party_role", "bank_party_not_found"])
async def test_bank_party_errors(client: httpx.AsyncClient, ws: Workspace, code: str) -> None:
    acc = (await client.post(BANK, json=company_account(), headers=ws.headers())).json()
    if code == "bank_party_role":
        wrong = [(await a_party(client, ws, ["customer"], name="Synthetic Buyer"))["id"]]
    else:
        archived = await a_party(client, ws, ["bank"])
        r = await client.delete(
            f"{PARTIES}/{archived['id']}", headers=if_match(ws.headers(), archived["version"])
        )
        assert r.status_code == 204, r.text
        wrong = [str(uuid.uuid4()), archived["id"]]
    for party_id in wrong:
        r = await client.post(
            BANK, json=company_account(label="USD 2", bank_party_id=party_id), headers=ws.headers()
        )
        assert r.status_code == 422, r.text
        assert r.json()["details"]["code"] == code
        r = await client.patch(
            f"{BANK}/{acc['id']}",
            json={"bank_party_id": party_id},
            headers=if_match(ws.headers(), acc["version"]),
        )
        assert r.status_code == 422, r.text
        assert r.json()["details"]["code"] == code
    # Nothing was stored.
    seen = (await client.get(f"{BANK}/{acc['id']}", headers=ws.headers())).json()
    assert (seen["bank_party_id"], seen["version"]) == (None, acc["version"])


async def test_other_tenant_party_not_found(
    client: httpx.AsyncClient, ws: Workspace, other_ws: Workspace
) -> None:
    theirs = await a_party(client, other_ws, ["bank"])
    r = await client.post(
        BANK, json=company_account(bank_party_id=theirs["id"]), headers=ws.headers()
    )
    assert r.status_code == 422, r.text
    assert r.json()["details"]["code"] == "bank_party_not_found"
    acc = (await client.post(BANK, json=company_account(), headers=ws.headers())).json()
    r = await client.patch(
        f"{BANK}/{acc['id']}",
        json={"bank_party_id": theirs["id"]},
        headers=if_match(ws.headers(), acc["version"]),
    )
    assert r.status_code == 422, r.text
    assert r.json()["details"]["code"] == "bank_party_not_found"


async def test_permissions(client: httpx.AsyncClient, ws: Workspace) -> None:
    bank = await a_party(client, ws, ["bank"])
    acc = (await client.post(BANK, json=company_account(), headers=ws.headers())).json()
    for role in (Role.ADMIN, Role.SALES, Role.OPERATIONS, Role.PURCHASING, Role.VIEWER):
        m = await add_member(client, ws, role)
        r = await client.post(
            BANK, json=company_account(label="x", bank_party_id=bank["id"]), headers=m.headers
        )
        assert r.status_code == 403, role
        r = await client.patch(
            f"{BANK}/{acc['id']}",
            json={"bank_party_id": bank["id"]},
            headers=if_match(m.headers, acc["version"]),
        )
        assert r.status_code == 403, role
    seen = (await client.get(f"{BANK}/{acc['id']}", headers=ws.headers())).json()
    assert seen["bank_party_id"] is None
