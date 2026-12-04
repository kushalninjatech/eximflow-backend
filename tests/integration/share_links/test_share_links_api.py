"""Share links end to end (ADR 0391, #214): create (token shown once, only its hash stored), reads
without the token, revoke, expiry, validation, commercial values and approvers, tenant isolation
with the any-state key lookup, and permissions. Synthetic data only."""

from __future__ import annotations

import hashlib
import uuid
from datetime import timedelta
from typing import Any

import httpx
from sqlalchemy import text

from app.core import clock
from app.core.config import get_settings
from app.core.constants import Role
from app.core.share_tokens import parse
from app.db.session import tenant_session
from app.models.document import Document
from app.repositories.share_link import ShareLinkRepository
from tests.integration.conftest import Workspace
from tests.integration.payments.money_support import ctx
from tests.integration.payments.support import API, customer, ok, shipment
from tests.integration.platform_access.support import SALES_NO_COSTS, create_role, member_with_role

LINKS = f"{API}/share-links"
SECRET_FIELDS = {"token", "url", "secret_hash", "key_id"}


# ---------------------------------------------------------------- builders


async def a_shipment(client: httpx.AsyncClient, ws: Workspace) -> str:
    return str((await shipment(client, ws, await customer(client, ws), None))["id"])


async def a_document(ws: Workspace, shipment_id: str | None) -> str:
    content = uuid.uuid4().bytes
    doc = Document(
        tenant_id=ws.tenant_id,
        lineage_id=uuid.uuid4(),
        document_type_code="CI",
        source="received",
        status="approved",
        shipment_id=uuid.UUID(shipment_id) if shipment_id else None,
        storage_key=f"synthetic/{uuid.uuid4().hex}.pdf",
        sha256=hashlib.sha256(content).hexdigest(),
        mime_type="application/pdf",
        size_bytes=len(content),
        original_filename="commercial-invoice.pdf",
    )
    async with tenant_session(ctx(ws), ws.sessions) as s:
        s.add(doc)
        await s.flush()
        return str(doc.id)


async def sql(ws: Workspace, statement: str, **params: Any) -> list[Any]:
    async with tenant_session(ctx(ws), ws.sessions) as s:
        result = await s.execute(text(statement), params)
        return list(result.all()) if statement.lstrip().upper().startswith("SELECT") else []


def body(shipment_id: str, **kw: Any) -> dict[str, Any]:
    return {
        "subject_type": "shipment",
        "shipment_id": shipment_id,
        "recipient_name": "Rahul (Seaways CHA)",
        "recipient_email": "rahul@seaways.example",
        "allow_download": False,
        "show_commercial": False,
        "expires_at": (clock.now() + timedelta(days=13)).isoformat(),
        **kw,
    }


async def create(
    client: httpx.AsyncClient,
    ws: Workspace,
    shipment_id: str,
    *,
    headers: dict[str, str] | None = None,
    code: int = 201,
    **kw: Any,
) -> dict[str, Any]:
    r = await client.post(LINKS, json=body(shipment_id, **kw), headers=headers or ws.headers())
    return ok(r, code)


def problem(r: httpx.Response, status: int, code: str) -> dict[str, Any]:
    assert r.status_code == status, r.text
    data: dict[str, Any] = r.json()
    assert data["details"]["code"] == code, data
    return data


async def audit_rows(ws: Workspace, link_id: str) -> list[str]:
    rows = await sql(
        ws,
        "SELECT action FROM audit_log WHERE subject_type = 'share_link' AND subject_id = :id"
        " ORDER BY created_at",
        id=uuid.UUID(link_id),
    )
    return [str(r[0]) for r in rows]


async def event_types(ws: Workspace, link_id: str) -> list[str]:
    rows = await sql(
        ws,
        "SELECT type FROM domain_events WHERE subject_type = 'share_link' AND subject_id = :id",
        id=uuid.UUID(link_id),
    )
    return sorted(str(r[0]) for r in rows)


async def lookup(ws: Workspace, key_id: str) -> uuid.UUID | None:
    """`tenant_for_share_link` from inside `ws`'s own tenant transaction."""
    async with tenant_session(ctx(ws), ws.sessions) as s:
        return await ShareLinkRepository(s).tenant_for_key(key_id)


# ---------------------------------------------------------------- AC1


async def test_ac1_create_returns_token_once(client: httpx.AsyncClient, ws: Workspace) -> None:
    ship = await a_shipment(client, ws)
    created = await create(client, ws, ship)

    token = created["token"]
    parsed = parse(token)
    assert parsed is not None
    assert created["url"] == f"{get_settings().web_app_url.rstrip('/')}/s/{token}"
    assert created["token_hint"] == token[-4:]
    assert created["status"] == "active"
    assert created["view_count"] == 0
    assert created["last_viewed_at"] is None
    assert created["shipment_id"] == ship
    assert created["shipment_ref"]
    assert created["created_by_name"] == "Synthetic Owner"
    assert created["document_ids"] == []

    # Only the hash is stored: no column holds the token.
    [row] = await sql(ws, "SELECT * FROM share_links WHERE id = :id", id=uuid.UUID(created["id"]))
    stored = dict(row._mapping)
    assert stored["secret_hash"] == hashlib.sha256(token.encode()).hexdigest()
    assert stored["key_id"] == parsed.key_id
    assert stored["token_hint"] == token[-4:]
    assert all(token not in str(v) for v in stored.values())
    secret = token.split(".", 1)[1]
    assert all(secret not in str(v) for v in stored.values())

    # Audit and event, neither carrying the token.
    assert await audit_rows(ws, created["id"]) == ["create"]
    assert await event_types(ws, created["id"]) == ["share_link.created"]
    logged = await sql(
        ws,
        "SELECT summary || coalesce(changes::text, '') FROM audit_log WHERE subject_id = :id"
        " UNION ALL SELECT payload::text FROM domain_events WHERE subject_id = :id",
        id=uuid.UUID(created["id"]),
    )
    assert all(secret not in str(r[0]) for r in logged)


async def test_ac1_idempotent_retry_creates_nothing_and_never_repeats_the_token(
    client: httpx.AsyncClient, ws: Workspace
) -> None:
    ship = await a_shipment(client, ws)
    same = body(ship)
    headers = {**ws.headers(), "Idempotency-Key": f"share-{uuid.uuid4().hex}"}
    one = ok(await client.post(LINKS, json=same, headers=headers), 201)
    retry = await client.post(LINKS, json=same, headers=headers)
    data = problem(retry, 409, "share_token_shown_once")
    assert data["details"]["share_link_id"] == one["id"]
    assert one["token"] not in retry.text
    rows = await sql(
        ws, "SELECT count(*) FROM share_links WHERE shipment_id = :s", s=uuid.UUID(ship)
    )
    assert rows == [(1,)]
    assert await audit_rows(ws, one["id"]) == ["create"]
    # The stored response keeps the id only, never the token.
    stored = await sql(
        ws,
        "SELECT response_body::text FROM idempotency_keys WHERE key = :k",
        k=headers["Idempotency-Key"],
    )
    assert stored
    assert all(one["token"] not in str(r[0]) for r in stored)


# ---------------------------------------------------------------- AC2


async def test_ac2_reads_hide_token(client: httpx.AsyncClient, ws: Workspace) -> None:
    ship = await a_shipment(client, ws)
    other_ship = await a_shipment(client, ws)
    older = await create(client, ws, ship, recipient_name="Older")
    newer = await create(client, ws, ship, recipient_name="Newer")
    await create(client, ws, other_ship)

    one = ok(await client.get(f"{LINKS}/{newer['id']}", headers=ws.headers()))
    assert not SECRET_FIELDS & set(one)
    assert newer["token"] not in str(one)
    expected = {k: v for k, v in newer.items() if k not in SECRET_FIELDS}
    assert one == expected

    page = ok(await client.get(LINKS, params={"shipment_id": ship}, headers=ws.headers()))
    assert [i["id"] for i in page["items"]] == [newer["id"], older["id"]]
    assert page["next_cursor"] is None
    for item in page["items"]:
        assert not SECRET_FIELDS & set(item)

    first = ok(
        await client.get(LINKS, params={"shipment_id": ship, "limit": 1}, headers=ws.headers())
    )
    assert [i["id"] for i in first["items"]] == [newer["id"]]
    second = ok(
        await client.get(
            LINKS,
            params={"shipment_id": ship, "limit": 1, "cursor": first["next_cursor"]},
            headers=ws.headers(),
        )
    )
    assert [i["id"] for i in second["items"]] == [older["id"]]
    assert newer["token"] not in str(page) + str(first) + str(second)


# ---------------------------------------------------------------- AC3


async def test_ac3_revoke(client: httpx.AsyncClient, ws: Workspace) -> None:
    ship = await a_shipment(client, ws)
    ops = await ws.add_member(Role.OPERATIONS, name="Asha Ops")
    link = await create(client, ws, ship)

    r = await client.delete(f"{LINKS}/{link['id']}", headers=ops)
    assert r.status_code == 204, r.text
    read = ok(await client.get(f"{LINKS}/{link['id']}", headers=ws.headers()))
    assert read["status"] == "revoked"
    assert read["revoked_at"] is not None
    assert read["revoked_by_name"] == "Asha Ops"
    [(revoked_by,)] = await sql(
        ws, "SELECT revoked_by FROM share_links WHERE id = :id", id=uuid.UUID(link["id"])
    )
    assert revoked_by is not None
    assert await audit_rows(ws, link["id"]) == ["create", "update"]
    assert await event_types(ws, link["id"]) == ["share_link.created", "share_link.revoked"]

    again = await client.delete(f"{LINKS}/{link['id']}", headers=ws.headers())
    assert again.status_code == 204, again.text
    assert await audit_rows(ws, link["id"]) == ["create", "update"]
    after = ok(await client.get(f"{LINKS}/{link['id']}", headers=ws.headers()))
    assert after["revoked_at"] == read["revoked_at"]
    assert after["revoked_by_name"] == "Asha Ops"

    revoked = ok(await client.get(LINKS, params={"status": "revoked"}, headers=ws.headers()))
    assert link["id"] in [i["id"] for i in revoked["items"]]
    active = ok(await client.get(LINKS, params={"status": "active"}, headers=ws.headers()))
    assert link["id"] not in [i["id"] for i in active["items"]]

    missing = await client.delete(f"{LINKS}/{uuid.uuid4()}", headers=ws.headers())
    assert missing.status_code == 404


# ---------------------------------------------------------------- AC4


async def test_ac4_expiry(client: httpx.AsyncClient, ws: Workspace) -> None:
    ship = await a_shipment(client, ws)
    now = clock.now()
    for when in (now - timedelta(minutes=1), now + timedelta(days=90, minutes=1)):
        r = await client.post(
            LINKS, json=body(ship, expires_at=when.isoformat()), headers=ws.headers()
        )
        problem(r, 422, "expiry_out_of_range")
    r = await client.post(LINKS, json=body(ship, expires_at=None), headers=ws.headers())
    assert r.status_code == 422

    start = clock.now().replace(microsecond=0)
    with clock.frozen_at(start):
        link = await create(client, ws, ship, expires_at=(start + timedelta(days=1)).isoformat())
        assert link["status"] == "active"
    with clock.frozen_at(start + timedelta(days=1)):
        read = ok(await client.get(f"{LINKS}/{link['id']}", headers=ws.headers()))
        assert read["status"] == "expired"
        expired = ok(
            await client.get(
                LINKS, params={"shipment_id": ship, "status": "expired"}, headers=ws.headers()
            )
        )
        assert [i["id"] for i in expired["items"]] == [link["id"]]
        active = ok(
            await client.get(
                LINKS, params={"shipment_id": ship, "status": "active"}, headers=ws.headers()
            )
        )
        assert active["items"] == []
    with clock.frozen_at(start + timedelta(hours=23)):
        read = ok(await client.get(f"{LINKS}/{link['id']}", headers=ws.headers()))
        assert read["status"] == "active"


# ---------------------------------------------------------------- AC5


async def test_ac5_validation(client: httpx.AsyncClient, ws: Workspace) -> None:
    ship = await a_shipment(client, ws)
    other_ship = await a_shipment(client, ws)
    mine = await a_document(ws, ship)
    theirs = await a_document(ws, other_ship)
    loose = await a_document(ws, None)

    r = await client.post(
        LINKS,
        json=body(ship, subject_type="document_set", document_ids=[mine, theirs, loose]),
        headers=ws.headers(),
    )
    data = problem(r, 422, "documents_not_on_shipment")
    assert set(data["details"]["document_ids"]) == {theirs, loose}

    r = await client.post(
        LINKS, json=body(ship, subject_type="document_set", document_ids=[]), headers=ws.headers()
    )
    problem(r, 422, "document_set_empty")

    link = await create(client, ws, ship, subject_type="document_set", document_ids=[mine])
    assert link["subject_type"] == "document_set"
    assert link["document_ids"] == [mine]

    # An archived document is no longer on the shipment for sharing.
    await sql(ws, "UPDATE documents SET archived_at = now() WHERE id = :id", id=uuid.UUID(mine))
    r = await client.post(
        LINKS,
        json=body(ship, subject_type="document_set", document_ids=[mine]),
        headers=ws.headers(),
    )
    problem(r, 422, "documents_not_on_shipment")

    cancelled = await a_shipment(client, ws)
    await sql(
        ws,
        "UPDATE shipments SET status = 'cancelled', cancel_reason = 'Buyer withdrew' WHERE id = :id",
        id=uuid.UUID(cancelled),
    )
    r = await client.post(LINKS, json=body(cancelled), headers=ws.headers())
    assert problem(r, 409, "shipment_not_shareable")["details"]["state"] == "cancelled"

    archived = await a_shipment(client, ws)
    await sql(ws, "UPDATE shipments SET archived_at = now() WHERE id = :id", id=uuid.UUID(archived))
    r = await client.post(LINKS, json=body(archived), headers=ws.headers())
    assert problem(r, 409, "shipment_not_shareable")["details"]["state"] == "archived"

    r = await client.post(LINKS, json=body(str(uuid.uuid4())), headers=ws.headers())
    assert r.status_code == 404, r.text

    rows = await sql(
        ws,
        "SELECT count(*) FROM share_links WHERE shipment_id IN (:a, :b)",
        a=uuid.UUID(cancelled),
        b=uuid.UUID(archived),
    )
    assert rows == [(0,)]


# ---------------------------------------------------------------- AC6


async def test_ac6_commercial_and_approval(client: httpx.AsyncClient, ws: Workspace) -> None:
    """Option C of the orchestrator's amendment (ADR 0391): the approval service can't propose
    a person's own internal request, so commercial values or downloads need `approvals:decide`
    and a member without it is refused (403) rather than given a link pending approval."""
    ship = await a_shipment(client, ws)

    no_costs = await member_with_role(client, ws, await create_role(client, ws, SALES_NO_COSTS))
    r = await client.post(LINKS, json=body(ship, show_commercial=True), headers=no_costs)
    problem(r, 403, "share_commercial_not_allowed")
    r = await client.post(LINKS, json=body(ship, allow_download=True), headers=no_costs)
    problem(r, 403, "share_link_needs_approver")
    plain = await create(client, ws, ship, headers=no_costs)
    assert plain["status"] == "active"

    sees_costs = {**SALES_NO_COSTS, "name": "Sales who sees costs", "hidden_fields": []}
    no_approver = await member_with_role(client, ws, await create_role(client, ws, sees_costs))
    for flag in ("show_commercial", "allow_download"):
        r = await client.post(LINKS, json=body(ship, **{flag: True}), headers=no_approver)
        problem(r, 403, "share_link_needs_approver")

    for headers in (ws.headers(), await ws.add_member(Role.OPERATIONS)):
        link = await create(
            client, ws, ship, headers=headers, show_commercial=True, allow_download=True
        )
        assert link["status"] == "active"
        assert link["show_commercial"] is True
        assert link["allow_download"] is True

    # Nothing was proposed: no approval rows, no link held pending.
    assert await sql(ws, "SELECT count(*) FROM approvals") == [(0,)]
    assert await sql(ws, "SELECT count(*) FROM share_links WHERE NOT approved") == [(0,)]
    rows = await sql(
        ws, "SELECT count(*) FROM share_links WHERE shipment_id = :s", s=uuid.UUID(ship)
    )
    assert rows == [(3,)]


# ---------------------------------------------------------------- AC7


async def test_ac7_other_tenant_and_lookup(
    client: httpx.AsyncClient, ws: Workspace, other_ws: Workspace
) -> None:
    ship = await a_shipment(client, ws)
    link = await create(client, ws, ship)
    revoked = await create(client, ws, ship)
    expiring = await create(client, ws, ship)

    assert (await client.get(f"{LINKS}/{link['id']}", headers=other_ws.headers())).status_code == (
        404
    )
    r = await client.delete(f"{LINKS}/{link['id']}", headers=other_ws.headers())
    assert r.status_code == 404
    listed = ok(await client.get(LINKS, headers=other_ws.headers()))
    assert listed["items"] == []
    listed = ok(await client.get(LINKS, params={"shipment_id": ship}, headers=other_ws.headers()))
    assert listed["items"] == []
    # The other workspace can't share this workspace's shipment either.
    r = await client.post(LINKS, json=body(ship), headers=other_ws.headers())
    assert r.status_code == 404
    still = ok(await client.get(f"{LINKS}/{link['id']}", headers=ws.headers()))
    assert still["status"] == "active"

    # The lookup returns the owning tenant whatever the state, from any tenant's transaction,
    # and NULL for an unknown key id.
    assert (await client.delete(f"{LINKS}/{revoked['id']}", headers=ws.headers())).status_code == (
        204
    )
    await sql(
        ws,
        "UPDATE share_links SET expires_at = now() - interval '1 day' WHERE id = :id",
        id=uuid.UUID(expiring["id"]),
    )
    await sql(
        ws, "UPDATE share_links SET approved = false WHERE id = :id", id=uuid.UUID(link["id"])
    )
    for created in (link, revoked, expiring):
        parsed = parse(created["token"])
        assert parsed is not None
        assert await lookup(other_ws, parsed.key_id) == ws.tenant_id
        assert await lookup(ws, parsed.key_id) == ws.tenant_id
    assert await lookup(other_ws, "abcdefghijklmnop") is None
    assert await lookup(ws, "") is None

    # The table itself stays invisible to another tenant.
    assert await sql(other_ws, "SELECT count(*) FROM share_links") == [(0,)]


# ---------------------------------------------------------------- AC8


async def test_ac8_permissions(client: httpx.AsyncClient, ws: Workspace) -> None:
    ship = await a_shipment(client, ws)
    link = await create(client, ws, ship)

    viewer = await ws.add_member(Role.VIEWER)
    r = await client.post(LINKS, json=body(ship), headers=viewer)
    assert r.status_code == 403, r.text
    r = await client.delete(f"{LINKS}/{link['id']}", headers=viewer)
    assert r.status_code == 403, r.text
    assert ok(await client.get(LINKS, headers=viewer))["items"]
    ok(await client.get(f"{LINKS}/{link['id']}", headers=viewer))

    finance = await ws.add_member(Role.FINANCE)
    r = await client.post(LINKS, json=body(ship), headers=finance)
    assert r.status_code == 403, r.text

    no_trade = {
        "name": "Directory only",
        "description": "Reads the workspace and master data, no trade records.",
        "permissions": ["tenant:read", "master:read"],
        "hidden_fields": [],
    }
    outsider = await member_with_role(client, ws, await create_role(client, ws, no_trade))
    assert (await client.get(LINKS, headers=outsider)).status_code == 403
    assert (await client.get(f"{LINKS}/{link['id']}", headers=outsider)).status_code == 403

    read = ok(await client.get(f"{LINKS}/{link['id']}", headers=ws.headers()))
    assert read["status"] == "active"
