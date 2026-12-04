"""Outside people over HTTP (ADR 0410): invite (one application-level invitation through the outbox,
never a member invitation), duplicate / role / access refusals, the grant set replaced atomically,
archive (suspends, keeps the grants, withdraws the invitation), resending the invitation, and the
permission checks."""

from __future__ import annotations

import uuid
from datetime import datetime, timedelta
from typing import Any

import httpx
import pytest
from sqlalchemy import select

from app.clients.auth.fake import FakeOrganizationDirectory
from app.clients.auth.sender import OrganizationActionSender
from app.clients.messaging.fake import FakeMessagingSender
from app.clients.ratelimit.fake import MemoryRateLimiter
from app.core import clock
from app.core.access_constants import AuthOutboxKind
from app.core.constants import Role
from app.db.session import tenant_session
from app.models.audit import AuditLog, DomainEvent
from app.models.external_user import ExternalAccessGrant, ExternalUser
from app.models.outbox import OutboxItem
from app.repositories.reliability import OutboxRepository
from app.services.outbox_dispatcher import OutboxDispatcher
from tests.integration.conftest import Workspace
from tests.integration.portals.support import (
    URL,
    Cast,
    auth_items,
    cast,
    invite_body,
    match,
    purchase_order,
    selected,
    shipment,
    system_ctx,
)
from tests.integration.sales.support import ok, problem

READ_FIELDS = {
    "id",
    "email",
    "name",
    "kind",
    "party_id",
    "party_name",
    "party_country",
    "access",
    "language",
    "status",
    "invited_at",
    "invited_by_name",
    "invite_expires_at",
    "last_seen_at",
    "pending_uploads",
    "version",
    "archived_at",
    "created_at",
    "updated_at",
}


@pytest.fixture
async def c(client: httpx.AsyncClient, ws: Workspace) -> Cast:
    return await cast(client, ws)


async def invite(
    client: httpx.AsyncClient, ws: Workspace, body: dict[str, Any], **headers: str
) -> dict[str, Any]:
    return await ok(await client.post(URL, json=body, headers={**ws.headers(), **headers}), 201)


async def dispatch(ws: Workspace, fake: FakeOrganizationDirectory) -> dict[uuid.UUID, str]:
    """Run the real outbox dispatcher with the auth sender on the fake directory."""
    sender = OrganizationActionSender(fake)
    dispatcher = OutboxDispatcher.on_sessions(
        ws.sessions,
        FakeMessagingSender(),
        MemoryRateLimiter(),
        actions={kind: sender for kind in sender.kinds},
    )
    return (await dispatcher.dispatch_tenant(ws.tenant_id)).outcomes


async def stored_grants(ws: Workspace, external_user_id: str) -> set[tuple[str, str]]:
    async with tenant_session(system_ctx(ws), ws.sessions) as s:
        stmt = select(ExternalAccessGrant).where(
            ExternalAccessGrant.external_user_id == uuid.UUID(external_user_id)
        )
        return {(g.subject_type, str(g.subject_id)) for g in (await s.execute(stmt)).scalars()}


async def stored_row(ws: Workspace, external_user_id: str) -> ExternalUser:
    async with tenant_session(system_ctx(ws), ws.sessions) as s:
        row = await s.get(ExternalUser, uuid.UUID(external_user_id))
        assert row is not None
        return row


async def history(ws: Workspace, external_user_id: str) -> tuple[list[str], list[str]]:
    """(audit actions, event types) of the person, oldest first."""
    subject = uuid.UUID(external_user_id)
    async with tenant_session(system_ctx(ws), ws.sessions) as s:
        audits = (
            await s.execute(
                select(AuditLog.action)
                .where(AuditLog.subject_type == "external_user", AuditLog.subject_id == subject)
                .order_by(AuditLog.created_at)
            )
        ).scalars()
        events = (
            await s.execute(
                select(DomainEvent.type)
                .where(
                    DomainEvent.subject_type == "external_user", DomainEvent.subject_id == subject
                )
                .order_by(DomainEvent.created_at)
            )
        ).scalars()
        return list(audits), list(events)


# ---------------------------------------------------------------- AC1


async def test_ac1_invite_creates_and_enqueues(
    client: httpx.AsyncClient, ws: Workspace, c: Cast
) -> None:
    exp = await shipment(client, ws, c.buyer, cha_id=c.cha)
    body = invite_body(c.cha, access=selected([exp]), email="Ops@Harbourline-CHA.example ")
    created = await invite(client, ws, body, **{"Idempotency-Key": "k1"})

    assert set(created) == READ_FIELDS
    assert created["email"] == "ops@harbourline-cha.example"
    assert created["status"] == "invited"
    assert created["kind"] == "cha"
    assert created["party_id"] == c.cha
    assert created["party_name"].startswith("Harbourline CHA Synthetic")
    assert created["party_country"] == "IN"
    assert created["access"] == {
        "mode": "selected",
        "shipment_ids": [exp],
        "purchase_order_ids": [],
    }
    assert created["pending_uploads"] == 0
    assert created["version"] == 1
    assert created["invited_by_name"] == "Synthetic Owner"
    assert created["last_seen_at"] is None
    assert created["archived_at"] is None
    invited_at = datetime.fromisoformat(created["invited_at"])
    expires = datetime.fromisoformat(created["invite_expires_at"])
    assert expires - invited_at == timedelta(days=7)

    # The same Idempotency-Key replays the answer: one row, one invitation.
    again = await invite(client, ws, body, **{"Idempotency-Key": "k1"})
    assert again["id"] == created["id"]

    items = await auth_items(ws)
    assert len(items) == 1
    [item] = items
    assert item.kind == AuthOutboxKind.EXTERNAL_INVITE.value  # never auth.invitation.create
    assert item.idempotency_key == f"external-user:{created['id']}:invite:1"
    assert item.subject_type == "external_user"
    assert str(item.subject_id) == created["id"]
    assert item.payload["email"] == "ops@harbourline-cha.example"
    assert item.payload["external_user_id"] == created["id"]
    assert item.payload["expires_in_days"] == 7
    assert "org_external_id" not in item.payload
    assert "role" not in item.payload

    # Dispatched: one application invitation, no organization invitation.
    fake = FakeOrganizationDirectory()
    outcomes = await dispatch(ws, fake)
    assert outcomes == {item.id: "sent"}
    assert [r.external_user_id for r in fake.user_invitations.values()] == [created["id"]]
    assert fake.invitations == {}

    # Not a member: the members list doesn't show them.
    members = await ok(await client.get("/api/v1/workspace/members", headers=ws.headers()))
    assert body["email"].strip().lower() not in str(members)

    assert await history(ws, created["id"]) == (["create"], ["external_user.invited"])
    r = await client.get(f"{URL}/{created['id']}", headers=ws.headers())
    assert (await ok(r))["id"] == created["id"]
    assert r.headers["ETag"] == 'W/"1"'


# ---------------------------------------------------------------- AC2


async def test_ac2_duplicate_role_and_access_errors(
    client: httpx.AsyncClient, ws: Workspace, other_ws: Workspace, c: Cast
) -> None:
    first = await invite(client, ws, invite_body(c.cha))

    # Same live address (any case) in the workspace.
    dup = invite_body(c.cha, email=first["email"].upper())
    problem(await client.post(URL, json=dup, headers=ws.headers()), 409, "external_user_exists")

    # The party's roles must match the kind.
    for kind, party_id in (
        ("buyer", c.supplier),
        ("supplier", c.buyer),
        ("cha", c.forwarder),
        ("forwarder", c.cha),
    ):
        r = await client.post(URL, json=invite_body(party_id, kind=kind), headers=ws.headers())
        problem(r, 422, "party_role_mismatch")

    # An unknown party.
    r = await client.post(URL, json=invite_body(str(uuid.uuid4())), headers=ws.headers())
    problem(r, 404, "party_not_found")

    # Selected records that aren't this party's in this role.
    others = await shipment(client, ws, c.buyer, cha_id=c.other_cha)
    po = await purchase_order(client, ws, c.supplier)
    foreign = await shipment(client, other_ws, (await cast(client, other_ws)).buyer)
    for kind, party_id, access, missing in (
        ("cha", c.cha, selected([others]), {"shipment_ids": [others], "purchase_order_ids": []}),
        ("cha", c.cha, selected(orders=[po]), {"shipment_ids": [], "purchase_order_ids": [po]}),
        ("buyer", c.buyer, selected(orders=[po]), {"shipment_ids": [], "purchase_order_ids": [po]}),
        ("cha", c.cha, selected([foreign]), {"shipment_ids": [foreign], "purchase_order_ids": []}),
    ):
        body = invite_body(party_id, kind=kind, access=access)
        found = problem(
            await client.post(URL, json=body, headers=ws.headers()), 422, "access_record_not_found"
        )
        assert {k: found["details"][k] for k in missing} == missing

    # Nothing was written by the refusals: one row, one invitation.
    listed = await ok(await client.get(URL, headers=ws.headers()))
    assert [i["id"] for i in listed["items"]] == [first["id"]]
    assert len(await auth_items(ws)) == 1

    # Once archived, the address can be invited again.
    r = await client.delete(f"{URL}/{first['id']}", headers={**ws.headers(), **match(1)})
    assert r.status_code == 204, r.text
    again = await invite(client, ws, invite_body(c.cha, email=first["email"]))
    assert again["id"] != first["id"]


# ---------------------------------------------------------------- AC3


async def test_ac3_grants_replace_atomically(
    client: httpx.AsyncClient, ws: Workspace, c: Cast
) -> None:
    s1 = await shipment(client, ws, c.buyer, shipper_id=c.supplier)
    s2 = await shipment(client, ws, c.buyer, shipper_id=c.supplier)
    po = await purchase_order(client, ws, c.supplier)
    body = invite_body(c.supplier, kind="supplier", access=selected([s1, s1], [po]))
    person = await invite(client, ws, body)
    pid = person["id"]
    assert person["access"] == {
        "mode": "selected",
        "shipment_ids": [s1],
        "purchase_order_ids": [po],
    }
    assert await stored_grants(ws, pid) == {("shipment", s1), ("purchase_order", po)}

    # PATCH replaces the whole set.
    item = f"{URL}/{pid}"
    r = await client.patch(
        item, json={"access": selected([s2])}, headers={**ws.headers(), **match(1)}
    )
    updated = await ok(r)
    assert updated["access"] == {"mode": "selected", "shipment_ids": [s2], "purchase_order_ids": []}
    assert updated["version"] == 2
    assert r.headers["ETag"] == 'W/"2"'
    assert await stored_grants(ws, pid) == {("shipment", s2)}

    # One bad id refuses the whole change: the stored set and the version stay.
    bad = selected([s1, str(uuid.uuid4())], [po])
    r = await client.patch(item, json={"access": bad}, headers={**ws.headers(), **match(2)})
    problem(r, 422, "access_record_not_found")
    assert await stored_grants(ws, pid) == {("shipment", s2)}
    assert (await ok(await client.get(item, headers=ws.headers())))["version"] == 2

    # all_for_party stores no grants.
    everything = {"mode": "all_for_party", "shipment_ids": [], "purchase_order_ids": []}
    r = await client.patch(item, json={"access": everything}, headers={**ws.headers(), **match(2)})
    assert (await ok(r))["access"] == everything
    assert await stored_grants(ws, pid) == set()
    # The same access again is no change: no new version, no history entry.
    r = await client.patch(item, json={"access": everything}, headers={**ws.headers(), **match(3)})
    assert (await ok(r))["version"] == 3

    # Name and language change too; If-Match is required and must be current.
    r = await client.patch(item, json={"name": "Ravi S."}, headers=ws.headers())
    assert r.status_code == 428, r.text
    r = await client.patch(item, json={"name": "Ravi S."}, headers={**ws.headers(), **match(2)})
    assert r.status_code == 412, r.text
    r = await client.patch(
        item, json={"name": "Ravi S.", "language": "de"}, headers={**ws.headers(), **match(3)}
    )
    done = await ok(r)
    assert (done["name"], done["language"], done["version"]) == ("Ravi S.", "de", 4)
    # The same values again change nothing.
    r = await client.patch(item, json={"name": "Ravi S."}, headers={**ws.headers(), **match(4)})
    assert (await ok(r))["version"] == 4

    audits, events = await history(ws, pid)
    assert audits == ["create", "update", "update", "update"]
    assert events == ["external_user.invited", *["external_user.updated"] * 3]


# ---------------------------------------------------------------- AC4


async def test_ac4_archive_suspends(client: httpx.AsyncClient, ws: Workspace, c: Cast) -> None:
    exp = await shipment(client, ws, c.buyer, forwarder_id=c.forwarder)
    person = await invite(
        client, ws, invite_body(c.forwarder, kind="forwarder", access=selected([exp]))
    )
    pid = person["id"]
    item = f"{URL}/{pid}"

    r = await client.delete(item, headers=ws.headers())
    assert r.status_code == 428, r.text
    r = await client.delete(item, headers={**ws.headers(), **match(7)})
    assert r.status_code == 412, r.text
    r = await client.delete(item, headers={**ws.headers(), **match(1)})
    assert r.status_code == 204, r.text

    archived = await ok(await client.get(item, headers=ws.headers()))
    assert archived["archived_at"] is not None
    assert archived["status"] == "suspended"
    assert archived["access"]["shipment_ids"] == [exp]  # grants kept for history
    assert await stored_grants(ws, pid) == {("shipment", exp)}

    # Out of lists unless asked for (owners and admins hold records:archived).
    listed = await ok(await client.get(URL, headers=ws.headers()))
    assert listed["items"] == []
    listed = await ok(
        await client.get(URL, params={"include_archived": "true"}, headers=ws.headers())
    )
    assert [i["id"] for i in listed["items"]] == [pid]

    # The invitation hadn't left yet: it is cancelled, nothing to revoke.
    [inv] = await auth_items(ws, pid)
    assert inv.status == "cancelled"

    # No more writes to an archived person.
    r = await client.delete(item, headers={**ws.headers(), **match(2)})
    problem(r, 409, "subject_archived")
    r = await client.patch(item, json={"name": "X"}, headers={**ws.headers(), **match(2)})
    problem(r, 409, "subject_archived")

    assert await history(ws, pid) == (
        ["create", "archive"],
        ["external_user.invited", "external_user.archived"],
    )


async def test_ac4_archive_revokes_a_sent_invitation(
    client: httpx.AsyncClient, ws: Workspace, c: Cast
) -> None:
    person = await invite(client, ws, invite_body(c.cha))
    fake = FakeOrganizationDirectory()
    await dispatch(ws, fake)
    [external_id] = fake.user_invitations

    r = await client.delete(f"{URL}/{person['id']}", headers={**ws.headers(), **match(1)})
    assert r.status_code == 204, r.text
    invite_item, revoke_item = await auth_items(ws, person["id"])
    assert invite_item.status == "sent"
    assert revoke_item.kind == AuthOutboxKind.EXTERNAL_REVOKE.value
    assert revoke_item.payload["external_id"] == external_id
    assert revoke_item.idempotency_key == f"external-user:{person['id']}:revoke:1"
    assert (await stored_row(ws, person["id"])).invitation_external_id == external_id

    await dispatch(ws, fake)
    assert fake.revoked_user_invitations == [external_id]
    assert fake.revoked == []  # never the organization path


async def test_ac4_suspend_and_reactivate(
    client: httpx.AsyncClient, ws: Workspace, c: Cast
) -> None:
    person = await invite(client, ws, invite_body(c.cha))
    item = f"{URL}/{person['id']}"
    r = await client.patch(item, json={"status": "suspended"}, headers={**ws.headers(), **match(1)})
    assert (await ok(r))["status"] == "suspended"
    # Never signed in: lifting the suspension puts them back to invited.
    r = await client.patch(item, json={"status": "active"}, headers={**ws.headers(), **match(2)})
    assert (await ok(r))["status"] == "invited"
    r = await client.patch(item, json={"status": "invited"}, headers={**ws.headers(), **match(3)})
    assert r.status_code == 422, r.text


async def test_ac4_archive_after_suspend_withdraws_the_invitation(
    client: httpx.AsyncClient, ws: Workspace, c: Cast
) -> None:
    # Suspended before signing in: the invitation is still open, so archive withdraws it.
    pending = await invite(client, ws, invite_body(c.cha))
    item = f"{URL}/{pending['id']}"
    r = await client.patch(item, json={"status": "suspended"}, headers={**ws.headers(), **match(1)})
    assert (await ok(r))["status"] == "suspended"
    r = await client.delete(item, headers={**ws.headers(), **match(2)})
    assert r.status_code == 204, r.text
    [inv] = await auth_items(ws, pending["id"])
    assert inv.status == "cancelled"

    # The same once the invitation has left: a revoke item for the provider's id.
    sent = await invite(client, ws, invite_body(c.cha))
    fake = FakeOrganizationDirectory()
    await dispatch(ws, fake)
    [external_id] = fake.user_invitations
    item = f"{URL}/{sent['id']}"
    r = await client.patch(item, json={"status": "suspended"}, headers={**ws.headers(), **match(1)})
    await ok(r)
    r = await client.delete(item, headers={**ws.headers(), **match(2)})
    assert r.status_code == 204, r.text
    invite_item, revoke_item = await auth_items(ws, sent["id"])
    assert invite_item.status == "sent"
    assert revoke_item.kind == AuthOutboxKind.EXTERNAL_REVOKE.value
    assert revoke_item.payload["external_id"] == external_id
    await dispatch(ws, fake)
    assert fake.revoked_user_invitations == [external_id]


async def test_ac4_invitation_being_sent_is_refused_then_revoked(
    client: httpx.AsyncClient, ws: Workspace, c: Cast
) -> None:
    person = await invite(client, ws, invite_body(c.cha))
    pid = person["id"]
    item = f"{URL}/{pid}"
    [inv] = await auth_items(ws, pid)
    # The dispatcher has claimed the invitation and is sending it right now.
    async with tenant_session(system_ctx(ws), ws.sessions) as s:
        claimed = await s.get(OutboxItem, inv.id)
        assert claimed is not None
        attempt = await OutboxRepository(s).begin_attempt(
            claimed, lease_until=clock.now() + timedelta(minutes=5)
        )

    # Neither cancellable nor revocable yet: refused, nothing changes, the caller retries.
    r = await client.delete(item, headers={**ws.headers(), **match(1)})
    problem(r, 409, "external_user_invite_sending")
    r = await client.post(f"{item}/resend-invite", headers={**ws.headers(), **match(1)})
    problem(r, 409, "external_user_invite_sending")
    current = await ok(await client.get(item, headers=ws.headers()))
    assert (current["status"], current["version"], current["archived_at"]) == ("invited", 1, None)
    assert [i.status for i in await auth_items(ws, pid)] == ["dispatching"]

    # Once it has been sent, the retry revokes it.
    async with tenant_session(system_ctx(ws), ws.sessions) as s:
        assert await OutboxRepository(s).mark_sent(
            inv.id, attempt=attempt, provider_message_id="inv_mid_send", now=clock.now()
        )
    r = await client.delete(item, headers={**ws.headers(), **match(1)})
    assert r.status_code == 204, r.text
    sent, revoke = await auth_items(ws, pid)
    assert sent.status == "sent"
    assert revoke.kind == AuthOutboxKind.EXTERNAL_REVOKE.value
    assert revoke.payload["external_id"] == "inv_mid_send"


# ---------------------------------------------------------------- AC5


async def test_ac5_resend_invite(client: httpx.AsyncClient, ws: Workspace, c: Cast) -> None:
    person = await invite(client, ws, invite_body(c.cha))
    pid = person["id"]
    resend = f"{URL}/{pid}/resend-invite"
    fake = FakeOrganizationDirectory()
    await dispatch(ws, fake)
    [first_external] = fake.user_invitations

    r = await client.post(resend, headers={**ws.headers(), **match(1)})
    again = await ok(r, 202)
    assert r.headers["ETag"] == 'W/"2"'
    assert again["status"] == "invited"
    assert again["version"] == 2
    assert again["invite_expires_at"] > person["invite_expires_at"]
    assert again["invited_at"] == person["invited_at"]
    _, revoke, second = await auth_items(ws, pid)
    assert revoke.kind == AuthOutboxKind.EXTERNAL_REVOKE.value
    assert revoke.payload["external_id"] == first_external
    assert second.kind == AuthOutboxKind.EXTERNAL_INVITE.value
    assert second.idempotency_key == f"external-user:{pid}:invite:2"

    # Resent again before it left: the pending one is cancelled, no revoke needed.
    r = await client.post(resend, headers=ws.headers())  # If-Match is optional here
    assert (await ok(r, 202))["version"] == 3
    items = await auth_items(ws, pid)
    assert [(i.kind.rsplit(".", 1)[-1], i.status) for i in items] == [
        ("create", "sent"),
        ("revoke", "pending"),
        ("create", "cancelled"),
        ("create", "pending"),
    ]
    assert items[-1].idempotency_key == f"external-user:{pid}:invite:3"

    # A stale ETag is refused.
    r = await client.post(resend, headers={**ws.headers(), **match(1)})
    assert r.status_code == 412, r.text

    # Only for someone still invited: status is checked before the version.
    r = await client.patch(
        f"{URL}/{pid}", json={"status": "suspended"}, headers={**ws.headers(), **match(3)}
    )
    await ok(r)
    r = await client.post(resend, headers={**ws.headers(), **match(1)})
    problem(r, 409, "external_user_not_invited")

    r = await client.post(f"{URL}/{uuid.uuid4()}/resend-invite", headers=ws.headers())
    problem(r, 404, "external_user_not_found")
    audits, events = await history(ws, pid)
    assert audits == ["create", "send", "send", "update"]
    assert events.count("external_user.invited") == 3


# ---------------------------------------------------------------- AC7


async def test_ac7_permissions(client: httpx.AsyncClient, ws: Workspace, c: Cast) -> None:
    person = await invite(client, ws, invite_body(c.cha))
    item = f"{URL}/{person['id']}"
    ops = await ws.add_member(Role.OPERATIONS)
    viewer = await ws.add_member(Role.VIEWER)
    finance = await ws.add_member(Role.FINANCE)
    for headers in (ops, viewer, finance):
        assert (await client.get(URL, headers=headers)).status_code == 403
        assert (await client.get(item, headers=headers)).status_code == 403
        r = await client.post(URL, json=invite_body(c.cha), headers=headers)
        assert r.status_code == 403, r.text
        r = await client.patch(item, json={"name": "X"}, headers={**headers, **match(1)})
        assert r.status_code == 403, r.text
        r = await client.delete(item, headers={**headers, **match(1)})
        assert r.status_code == 403, r.text
        r = await client.post(f"{item}/resend-invite", headers=headers)
        assert r.status_code == 403, r.text

    admin = await ws.add_member(Role.ADMIN)
    assert (await client.get(item, headers=admin)).status_code == 200
    r = await client.post(URL, json=invite_body(c.cha), headers=admin)
    assert r.status_code == 201, r.text
    # Nothing the refused calls asked for happened.
    assert (await ok(await client.get(item, headers=ws.headers())))["version"] == 1


async def test_list_filters_and_pages(client: httpx.AsyncClient, ws: Workspace, c: Cast) -> None:
    a = await invite(client, ws, invite_body(c.cha, name="Asha Synthetic"))
    b = await invite(client, ws, invite_body(c.buyer, kind="buyer", name="Bruno Synthetic"))
    d = await invite(client, ws, invite_body(c.supplier, kind="supplier", name="Dev Synthetic"))

    async def ids(**params: Any) -> list[str]:
        page = await ok(await client.get(URL, params=params, headers=ws.headers()))
        return [i["id"] for i in page["items"]]

    assert await ids() == [d["id"], b["id"], a["id"]]  # newest first
    assert await ids(kind="buyer") == [b["id"]]
    assert await ids(party_id=c.supplier) == [d["id"]]
    assert await ids(q="asha") == [a["id"]]
    assert await ids(q="Rhein Chemie") == [b["id"]]  # the company's name
    assert await ids(q="100%_") == []
    assert await ids(status="invited") == [d["id"], b["id"], a["id"]]
    assert await ids(status="active") == []

    first = await ok(await client.get(URL, params={"limit": 2}, headers=ws.headers()))
    assert len(first["items"]) == 2
    assert first["next_cursor"]
    rest = await ok(
        await client.get(
            URL, params={"limit": 2, "cursor": first["next_cursor"]}, headers=ws.headers()
        )
    )
    assert [i["id"] for i in rest["items"]] == [a["id"]]
    assert rest["next_cursor"] is None

    problem(
        await client.get(f"{URL}/{uuid.uuid4()}", headers=ws.headers()),
        404,
        "external_user_not_found",
    )
