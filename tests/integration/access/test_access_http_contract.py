"""HTTP contract of every versioned C0 record (ADR 0009 §4-5, API_PLAN §0): creates replay on the
same `Idempotency-Key` and refuse it with another body, writes need a current `If-Match`, unknown
and other workspaces' ids are 404, and the ETag follows the version."""

from __future__ import annotations

import uuid
from collections.abc import Awaitable, Callable
from dataclasses import dataclass
from typing import Any

import httpx
import pytest
from sqlalchemy import text

from app.core.constants import ActorType
from app.core.tenancy import TenantContext
from app.db.session import tenant_session
from tests.access_support import DE_IBAN, IEC, IN_ACCOUNT
from tests.integration.access.conftest import API, if_match
from tests.integration.access.test_bank_accounts import company_account, supplier, supplier_account
from tests.integration.conftest import Workspace


@dataclass(frozen=True)
class Resource:
    name: str
    table: str
    collection: Callable[[httpx.AsyncClient, Workspace], Awaitable[str]]
    body: dict[str, Any]
    other_body: dict[str, Any]
    patch: dict[str, Any]


async def _fixed(path: str) -> str:
    return f"{API}{path}"


async def _party_accounts(client: httpx.AsyncClient, ws: Workspace) -> str:
    return f"{API}/parties/{await supplier(client, ws)}/bank-accounts"


RESOURCES = [
    Resource(
        "registrations",
        "company_registrations",
        lambda c, w: _fixed("/registrations"),
        {"type_code": "IEC", "number": IEC},
        {"type_code": "IEC", "number": IEC, "notes": "different"},
        {"notes": "Renewed online"},
    ),
    Resource(
        "company bank accounts",
        "company_bank_accounts",
        lambda c, w: _fixed("/bank-accounts"),
        company_account(),
        company_account(label="Another label"),
        {"label": "USD collections"},
    ),
    Resource(
        "party bank accounts",
        "party_bank_accounts",
        _party_accounts,
        supplier_account(),
        supplier_account(label="Another label"),
        {"label": "EUR collections"},
    ),
    Resource(
        "payment terms",
        "payment_terms",
        lambda c, w: _fixed("/payment-terms"),
        {"name": "Sight LC", "components": [{"kind": "lc_sight", "percent": "100"}]},
        {"name": "Sight LC 2", "components": [{"kind": "lc_sight", "percent": "100"}]},
        {"name": "LC at sight"},
    ),
]
IDS = [r.name for r in RESOURCES]


async def _count(ws: Workspace, table: str) -> int:
    ctx = TenantContext(tenant_id=ws.tenant_id, actor_type=ActorType.SYSTEM)
    async with tenant_session(ctx, ws.sessions) as s:
        n: int = (await s.execute(text(f"SELECT count(*) FROM {table}"))).scalar_one()
    return n


async def _create(
    client: httpx.AsyncClient, ws: Workspace, res: Resource
) -> tuple[str, dict[str, Any]]:
    url = await res.collection(client, ws)
    r = await client.post(url, json=res.body, headers=ws.headers())
    assert r.status_code == 201, r.text
    body: dict[str, Any] = r.json()
    assert r.headers["etag"] == f'W/"{body["version"]}"'
    return url, body


@pytest.mark.parametrize("res", RESOURCES, ids=IDS)
async def test_same_idempotency_key_replays_the_create(
    client: httpx.AsyncClient, ws: Workspace, res: Resource
) -> None:
    url = await res.collection(client, ws)
    headers = {**ws.headers(), "Idempotency-Key": f"key-{uuid.uuid4()}"}
    before = await _count(ws, res.table)
    first = await client.post(url, json=res.body, headers=headers)
    assert first.status_code == 201, first.text
    again = await client.post(url, json=res.body, headers=headers)
    assert again.status_code == 201, again.text
    assert again.json()["id"] == first.json()["id"]
    assert await _count(ws, res.table) == before + 1
    other = await client.post(url, json=res.other_body, headers=headers)
    assert other.status_code == 409, other.text
    assert await _count(ws, res.table) == before + 1


@pytest.mark.parametrize("res", RESOURCES, ids=IDS)
async def test_writes_need_a_current_if_match(
    client: httpx.AsyncClient, ws: Workspace, res: Resource
) -> None:
    url, created = await _create(client, ws, res)
    item = f"{url}/{created['id']}"
    h = ws.headers()
    assert (await client.patch(item, json=res.patch, headers=h)).status_code == 428
    assert (await client.delete(item, headers=h)).status_code == 428
    stale = created["version"] + 7
    r = await client.patch(item, json=res.patch, headers=if_match(h, stale))
    assert r.status_code == 412, r.text
    assert r.headers["content-type"].startswith("application/problem+json")
    assert (await client.delete(item, headers=if_match(h, stale))).status_code == 412

    ok = await client.patch(item, json=res.patch, headers=if_match(h, created["version"]))
    assert ok.status_code == 200, ok.text
    assert ok.json()["version"] == created["version"] + 1
    assert ok.headers["etag"] == f'W/"{created["version"] + 1}"'
    # The ETag a client loaded before the change is now stale.
    old = await client.patch(item, json=res.patch, headers=if_match(h, created["version"]))
    assert old.status_code == 412

    got = await client.get(item, headers=h)
    assert got.headers["etag"] == ok.headers["etag"]
    gone = await client.delete(item, headers=if_match(h, ok.json()["version"]))
    assert gone.status_code == 204, gone.text


@pytest.mark.parametrize("res", RESOURCES, ids=IDS)
async def test_unknown_and_other_workspace_ids_are_404(
    client: httpx.AsyncClient, ws: Workspace, other_ws: Workspace, res: Resource
) -> None:
    url, created = await _create(client, ws, res)
    for item in (f"{url}/{uuid.uuid4()}", f"{url}/{created['id']}"):
        h = other_ws.headers() if item.endswith(created["id"]) else ws.headers()
        assert (await client.get(item, headers=h)).status_code == 404, item
        r = await client.patch(item, json=res.patch, headers=if_match(h, 1))
        assert r.status_code == 404, item
        assert (await client.delete(item, headers=if_match(h, 1))).status_code == 404, item
    # Still there, unchanged, for its own workspace.
    mine = await client.get(f"{url}/{created['id']}", headers=ws.headers())
    assert mine.status_code == 200
    assert mine.json()["version"] == created["version"]


@pytest.mark.parametrize("res", RESOURCES, ids=IDS)
async def test_malformed_ids_and_unknown_fields_are_422(
    client: httpx.AsyncClient, ws: Workspace, res: Resource
) -> None:
    url = await res.collection(client, ws)
    h = ws.headers()
    assert (await client.get(f"{url}/not-a-uuid", headers=h)).status_code == 422
    r = await client.post(url, json={**res.body, "surprise": True}, headers=h)
    assert r.status_code == 422, r.text
    assert r.headers["content-type"].startswith("application/problem+json")


async def test_invitation_create_replays_on_the_same_idempotency_key(
    client: httpx.AsyncClient, ws: Workspace
) -> None:
    url = f"{API}/workspace/invitations"
    headers = {**ws.headers(), "Idempotency-Key": f"inv-{uuid.uuid4()}"}
    body = {"email": "replay@example.test", "role": "finance"}
    first = await client.post(url, json=body, headers=headers)
    assert first.status_code == 201, first.text
    again = await client.post(url, json=body, headers=headers)
    assert again.status_code == 201
    assert again.json()["id"] == first.json()["id"]
    other = await client.post(url, json={**body, "role": "sales"}, headers=headers)
    assert other.status_code == 409
    listed = (await client.get(url, headers=ws.headers())).json()["items"]
    assert [i["email"] for i in listed].count("replay@example.test") == 1
    # One outbox item: a replay never sends the email twice.
    ctx = TenantContext(tenant_id=ws.tenant_id, actor_type=ActorType.SYSTEM)
    async with tenant_session(ctx, ws.sessions) as s:
        n = (
            await s.execute(
                text("SELECT count(*) FROM outbox WHERE kind = 'auth.invitation.create'")
            )
        ).scalar_one()
    assert n == 1


async def test_bank_details_never_rest_in_the_idempotency_store(
    client: httpx.AsyncClient, ws: Workspace
) -> None:
    """ADR 0079: a bank account create keeps only the record id under its key; the replay reads
    the record again (same id, same masking rules as any read)."""
    company_url = f"{API}/bank-accounts"
    party_url = await _party_accounts(client, ws)
    for url, body in ((company_url, company_account()), (party_url, supplier_account())):
        headers = {**ws.headers(), "Idempotency-Key": f"bank-{uuid.uuid4()}"}
        first = await client.post(url, json=body, headers=headers)
        assert first.status_code == 201, first.text
        again = await client.post(url, json=body, headers=headers)
        assert again.status_code == 201, again.text
        assert again.json() == first.json()
    ctx = TenantContext(tenant_id=ws.tenant_id, actor_type=ActorType.SYSTEM)
    async with tenant_session(ctx, ws.sessions) as s:
        stored = (
            (await s.execute(text("SELECT response_body FROM idempotency_keys"))).scalars().all()
        )
    assert len(stored) == 2
    assert all(set(row) == {"id"} for row in stored)
    dump = repr(stored)
    assert IN_ACCOUNT not in dump
    assert DE_IBAN not in dump
