"""C0 records under the record framework (ADR 0078 amendment A1, ADRs 0074-0075): an archived
party's bank accounts are readable but refuse writes, archived lists are for owners and admins,
payment-term archiving answers the shared `has_dependents`, and registration renewal tasks live
on the registration."""

from __future__ import annotations

import uuid
from datetime import UTC, datetime

import httpx
import pytest

from app.core import clock
from app.core.constants import ActorType, Role
from app.core.tenancy import TenantContext
from app.services.timer_dispatch_service import TimerDispatchService
from tests.integration.access.conftest import API, add_member, if_match
from tests.integration.access.test_bank_accounts import supplier, supplier_account
from tests.integration.conftest import Workspace

NOW = datetime(2026, 12, 1, 6, 0, tzinfo=UTC)


async def _archive_party(client: httpx.AsyncClient, ws: Workspace, party_id: str) -> None:
    party = (await client.get(f"{API}/parties/{party_id}", headers=ws.headers())).json()
    r = await client.delete(
        f"{API}/parties/{party_id}", headers=if_match(ws.headers(), party["version"])
    )
    assert r.status_code == 204, r.text


async def test_an_archived_partys_bank_accounts_are_readable_but_refuse_writes(
    client: httpx.AsyncClient, ws: Workspace
) -> None:
    party_id = await supplier(client, ws)
    accounts = f"{API}/parties/{party_id}/bank-accounts"
    created = await client.post(accounts, json=supplier_account(), headers=ws.headers())
    assert created.status_code == 201, created.text
    account = created.json()
    item = f"{accounts}/{account['id']}"
    finance = await add_member(client, ws, Role.FINANCE)
    await _archive_party(client, ws, party_id)

    assert (await client.get(accounts, headers=ws.headers())).status_code == 200
    assert (await client.get(item, headers=ws.headers())).status_code == 200
    summary = await client.get(f"{API}/parties/{party_id}/summary", headers=ws.headers())
    assert summary.status_code == 200, summary.text

    writes = [
        await client.post(accounts, json=supplier_account(label="Second"), headers=ws.headers()),
        await client.patch(
            item, json={"label": "Renamed"}, headers=if_match(ws.headers(), account["version"])
        ),
        await client.delete(item, headers=if_match(ws.headers(), account["version"])),
        await client.post(
            f"{item}/verify",
            json={"method": "call_back", "note": "Called the number on file"},
            headers=finance.headers,
        ),
    ]
    for r in writes:
        assert r.status_code == 409, r.text
        assert r.json()["details"]["code"] == "subject_archived"
    # Restored, the party's accounts take writes again.
    restored = await client.post(f"{API}/parties/{party_id}/restore", headers=ws.headers())
    assert restored.status_code == 200, restored.text
    verify = await client.post(
        f"{item}/verify",
        json={"method": "call_back", "note": "Called the number on file"},
        headers=finance.headers,
    )
    assert verify.status_code == 200, verify.text


@pytest.mark.parametrize("path", ["/registrations", "/bank-accounts", "/payment-terms"])
async def test_archived_rows_in_c0_lists_are_for_owners_and_admins(
    client: httpx.AsyncClient, ws: Workspace, path: str
) -> None:
    params = {"include_archived": "true"}
    assert (
        await client.get(f"{API}{path}", params=params, headers=ws.headers())
    ).status_code == 200
    admin = await add_member(client, ws, Role.ADMIN)
    assert (
        await client.get(f"{API}{path}", params=params, headers=admin.headers)
    ).status_code == 200
    finance = await add_member(client, ws, Role.FINANCE)
    denied = await client.get(f"{API}{path}", params=params, headers=finance.headers)
    assert denied.status_code == 403, denied.text
    # Without the flag the list is theirs as before.
    assert (await client.get(f"{API}{path}", headers=finance.headers)).status_code == 200


async def test_archiving_a_default_payment_term_lists_the_parties_in_the_shared_shape(
    client: httpx.AsyncClient, ws: Workspace
) -> None:
    term = (
        await client.post(
            f"{API}/payment-terms",
            json={"name": "Advance", "components": [{"kind": "advance", "percent": "100"}]},
            headers=ws.headers(),
        )
    ).json()
    names = []
    for i in range(7):
        name = f"Synthetic Buyer {i}"
        names.append(name)
        r = await client.post(
            f"{API}/parties",
            json={"legal_name": name, "roles": ["customer"], "country": "DE",
                  "payment_term_id": term["id"]},
            headers=ws.headers(),
        )  # fmt: skip
        assert r.status_code == 201, r.text
    r = await client.delete(
        f"{API}/payment-terms/{term['id']}", headers=if_match(ws.headers(), term["version"])
    )
    assert r.status_code == 409
    body = r.json()
    assert body["details"]["code"] == "has_dependents"
    [parties] = body["details"]["dependents"]
    assert parties == {
        "subject_type": "party",
        "label": "Party",
        "count": 7,
        "refs": sorted(names)[:5],
    }
    assert "7 parties" in body["detail"]


async def test_registration_renewal_tasks_live_on_the_registration(
    client: httpx.AsyncClient, ws: Workspace
) -> None:
    with clock.frozen_at(NOW):
        r = await client.post(
            f"{API}/registrations",
            json={"type_code": "LUT", "number": "AD2703190001234", "valid_to": "2027-01-15"},
            headers=ws.headers(),
        )
        assert r.status_code == 201, r.text
    reg_id = r.json()["id"]
    ctx = TenantContext(tenant_id=ws.tenant_id, actor_type=ActorType.SYSTEM)
    # 30 days before expiry, 09:00 in the workspace time zone (UTC by default).
    at = datetime(2026, 12, 16, 10, 0, tzinfo=UTC)
    with clock.frozen_at(at):
        assert (await TimerDispatchService(ws.sessions).fire_due(ctx, now=at)).fired == 1
    params = {"subject_type": "company_registration", "subject_id": reg_id}
    listed = await client.get(f"{API}/tasks", params=params, headers=ws.headers())
    assert listed.status_code == 200, listed.text
    [task] = listed.json()["items"]
    assert task["title"].startswith("Renew Letter of Undertaking")
    # Everyone who sees the workspace sees the task; only settings managers change it.
    viewer = await add_member(client, ws, Role.VIEWER)
    assert (
        await client.get(f"{API}/tasks/{task['id']}", headers=viewer.headers)
    ).status_code == 200
    ops = await add_member(client, ws, Role.OPERATIONS)
    change = await client.patch(
        f"{API}/tasks/{task['id']}",
        json={"status": "done"},
        headers=if_match(ops.headers, task["version"]),
    )
    assert change.status_code == 403, change.text
    done = await client.patch(
        f"{API}/tasks/{task['id']}",
        json={"status": "done"},
        headers=if_match(ws.headers(), task["version"]),
    )
    assert done.status_code == 200, done.text
    # The registration takes notes like any record.
    note = await client.post(
        f"{API}/comments",
        json={"subject_type": "company_registration", "subject_id": reg_id, "body": "Filed"},
        headers=ws.headers(),
    )
    assert note.status_code == 201, note.text
    assert uuid.UUID(note.json()["id"])
