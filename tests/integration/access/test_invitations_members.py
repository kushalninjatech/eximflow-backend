"""Invitations through the auth provider (fake directory), acceptance via the webhook path,
member removal and last-owner protection (ADR 0077)."""

from __future__ import annotations

import uuid
from datetime import timedelta

import httpx
from sqlalchemy import select

from app.core import clock
from app.core.constants import ActorType, Role
from app.core.tenancy import TenantContext
from app.db.session import tenant_session
from app.models.outbox import OutboxItem
from tests.integration.access.conftest import API, Directory, add_member, clerk_joins
from tests.integration.conftest import Workspace

INV = f"{API}/workspace/invitations"


async def outbox(ws: Workspace) -> list[OutboxItem]:
    ctx = TenantContext(tenant_id=ws.tenant_id, actor_type=ActorType.SYSTEM)
    async with tenant_session(ctx, ws.sessions) as s:
        return list((await s.execute(select(OutboxItem).order_by(OutboxItem.created_at))).scalars())


def email() -> str:
    return f"invitee-{uuid.uuid4().hex[:8]}@example.test"


async def invite(
    client: httpx.AsyncClient, ws: Workspace, address: str, role: str = "sales", **kw: object
) -> httpx.Response:
    return await client.post(
        INV, json={"email": address, "role": role}, headers=kw.get("headers") or ws.headers()
    )


async def test_invite_send_accept_gives_the_invited_role(
    client: httpx.AsyncClient, ws: Workspace, directory: Directory
) -> None:
    address = email()
    r = await invite(client, ws, address.upper(), "purchasing")
    assert r.status_code == 201, r.text
    inv = r.json()
    assert (inv["email"], inv["role"], inv["status"]) == (address, "purchasing", "pending")

    items = [i for i in await outbox(ws) if i.kind == "auth.invitation.create"]
    assert len(items) == 1
    assert items[0].payload["email"] == address
    assert items[0].payload["org_external_id"] == ws.org
    assert "role" not in items[0].payload  # our role never travels

    report = await directory.dispatch()
    assert report.claimed >= 1
    (sent,) = directory.fake.invitations.values()
    assert sent.invitation_id == inv["id"]
    listed = (await client.get(INV, headers=ws.headers())).json()["items"]
    assert listed[0]["status"] == "sent"

    subject = await clerk_joins(ws, email=address)
    me = await client.get(f"{API}/me", headers=ws.headers(subject))
    assert me.status_code == 200
    assert me.json()["role"] == "purchasing"
    listed = (await client.get(INV, headers=ws.headers())).json()["items"]
    assert listed[0]["status"] == "accepted"
    assert listed[0]["accepted_at"]
    events = (
        await client.get(
            f"{API}/audit", params={"subject_type": "invitation"}, headers=ws.headers()
        )
    ).json()["items"]
    assert events


async def test_joining_without_an_invitation_stays_viewer(
    client: httpx.AsyncClient, ws: Workspace
) -> None:
    subject = await clerk_joins(ws, email=email())
    assert (await client.get(f"{API}/me", headers=ws.headers(subject))).json()["role"] == "viewer"


async def test_revoking_a_pending_invitation_cancels_its_outbox_item(
    client: httpx.AsyncClient, ws: Workspace, directory: Directory
) -> None:
    address = email()
    inv = (await invite(client, ws, address)).json()
    r = await client.delete(f"{INV}/{inv['id']}", headers=ws.headers())
    assert r.status_code == 200
    assert r.json()["status"] == "revoked"
    (item,) = [i for i in await outbox(ws) if i.kind == "auth.invitation.create"]
    assert item.status == "cancelled"
    await directory.dispatch()
    assert directory.fake.invitations == {}
    # Revoked twice: 409. Joined anyway (a race at the provider): no access.
    assert (await client.delete(f"{INV}/{inv['id']}", headers=ws.headers())).status_code == 409
    subject = await clerk_joins(ws, email=address)
    assert (await client.get(f"{API}/me", headers=ws.headers(subject))).status_code == 403


async def test_revoking_a_sent_invitation_revokes_it_at_the_provider(
    client: httpx.AsyncClient, ws: Workspace, directory: Directory
) -> None:
    inv = (await invite(client, ws, email())).json()
    await directory.dispatch()
    external = next(iter(directory.fake.invitations))
    assert (await client.delete(f"{INV}/{inv['id']}", headers=ws.headers())).status_code == 200
    revoke = [i for i in await outbox(ws) if i.kind == "auth.invitation.revoke"]
    assert len(revoke) == 1
    assert revoke[0].payload["external_id"] == external
    await directory.dispatch()
    assert directory.fake.revoked == [external]


async def test_failed_delivery_shows_failed(
    client: httpx.AsyncClient, ws: Workspace, directory: Directory
) -> None:
    from app.clients.auth.base import DirectoryError

    await invite(client, ws, email())
    directory.fake.fail_next = DirectoryError(
        "clerk refused: form_param_format_invalid", retryable=False
    )
    await directory.dispatch()
    (inv,) = (await client.get(INV, headers=ws.headers())).json()["items"]
    assert inv["status"] == "failed"
    assert inv["delivery_error"] == "provider_rejected"


async def test_invitation_rules(client: httpx.AsyncClient, ws: Workspace) -> None:
    address = email()
    assert (await invite(client, ws, address)).status_code == 201
    dup = await invite(client, ws, address)
    assert dup.status_code == 409
    assert dup.json()["details"]["code"] == "invitation_open"
    admin = await add_member(client, ws, Role.ADMIN)
    owner_by_admin = await invite(client, ws, email(), "owner", headers=admin.headers)
    assert owner_by_admin.status_code == 403
    assert (await invite(client, ws, email(), "finance", headers=admin.headers)).status_code == 201
    me = (await client.get(f"{API}/me", headers=admin.headers)).json()
    member = await invite(client, ws, me["email"], headers=admin.headers)
    assert member.status_code == 409
    assert member.json()["details"]["code"] == "already_member"
    bad = await invite(client, ws, "nobody", "sales")
    assert bad.status_code == 422


async def test_expired_invitation_reads_expired_and_gives_no_role(
    client: httpx.AsyncClient, ws: Workspace
) -> None:
    address = email()
    inv = (await invite(client, ws, address, "finance")).json()
    with clock.frozen_at(clock.now() + timedelta(days=8)):
        (row,) = (await client.get(INV, headers=ws.headers())).json()["items"]
        assert row["id"] == inv["id"]
        assert row["status"] == "expired"
        assert (await client.delete(f"{INV}/{inv['id']}", headers=ws.headers())).status_code == 409
        subject = await clerk_joins(ws, email=address)
    assert (await client.get(f"{API}/me", headers=ws.headers(subject))).json()["role"] == "viewer"


async def _statuses(client: httpx.AsyncClient, ws: Workspace, status: str) -> list[str]:
    r = await client.get(INV, params={"status": status}, headers=ws.headers())
    assert r.status_code == 200, r.text
    return [i["id"] for i in r.json()["items"]]


async def test_an_expired_invitation_can_be_sent_again(
    client: httpx.AsyncClient, ws: Workspace
) -> None:
    address = email()
    old = (await invite(client, ws, address, "finance")).json()
    with clock.frozen_at(clock.now() + timedelta(days=8)):
        again = await invite(client, ws, address, "finance")
        assert again.status_code == 201, again.text
        new = again.json()
        assert new["status"] == "pending"
        assert await _statuses(client, ws, "expired") == [old["id"]]
        assert await _statuses(client, ws, "pending") == [new["id"]]
        # Only the new one is open: a third invite is refused.
        assert (await invite(client, ws, address)).json()["details"]["code"] == "invitation_open"
        subject = await clerk_joins(ws, email=address)
    me = await client.get(f"{API}/me", headers=ws.headers(subject))
    assert me.json()["role"] == "finance"
    assert len([i for i in await outbox(ws) if i.kind == "auth.invitation.create"]) == 2


async def test_an_undeliverable_invitation_can_be_sent_again(
    client: httpx.AsyncClient, ws: Workspace, directory: Directory
) -> None:
    from app.clients.auth.base import DirectoryError

    address = email()
    old = (await invite(client, ws, address)).json()
    directory.fake.fail_next = DirectoryError("clerk refused: duplicate_record", retryable=False)
    await directory.dispatch()
    assert await _statuses(client, ws, "failed") == [old["id"]]
    again = await invite(client, ws, address)
    assert again.status_code == 201, again.text
    await directory.dispatch()
    assert await _statuses(client, ws, "sent") == [again.json()["id"]]
    assert await _statuses(client, ws, "failed") == [old["id"]]
    assert await _statuses(client, ws, "pending") == []


async def test_status_filter_reads_the_shown_status(
    client: httpx.AsyncClient, ws: Workspace, directory: Directory
) -> None:
    sent = (await invite(client, ws, email())).json()
    await directory.dispatch()
    pending = (await invite(client, ws, email())).json()
    revoked = (await invite(client, ws, email())).json()
    assert (await client.delete(f"{INV}/{revoked['id']}", headers=ws.headers())).status_code == 200
    assert await _statuses(client, ws, "sent") == [sent["id"]]
    assert await _statuses(client, ws, "pending") == [pending["id"]]
    assert await _statuses(client, ws, "revoked") == [revoked["id"]]
    both = await client.get(
        INV, params=[("status", "pending"), ("status", "sent")], headers=ws.headers()
    )
    assert {i["id"] for i in both.json()["items"]} == {sent["id"], pending["id"]}
    with clock.frozen_at(clock.now() + timedelta(days=8)):
        assert set(await _statuses(client, ws, "expired")) == {sent["id"], pending["id"]}
        assert await _statuses(client, ws, "sent") == []
    bad = await client.get(INV, params={"status": "bogus"}, headers=ws.headers())
    assert bad.status_code == 422


async def test_invitations_need_members_manage(client: httpx.AsyncClient, ws: Workspace) -> None:
    for role in (Role.SALES, Role.OPERATIONS, Role.PURCHASING, Role.FINANCE, Role.VIEWER):
        m = await add_member(client, ws, role)
        assert (await client.get(INV, headers=m.headers)).status_code == 403
        assert (await invite(client, ws, email(), headers=m.headers)).status_code == 403
        missing = await client.delete(f"{INV}/{uuid.uuid4()}", headers=m.headers)
        assert missing.status_code == 403
    assert (await client.delete(f"{INV}/{uuid.uuid4()}", headers=ws.headers())).status_code == 404


async def test_invitations_are_tenant_scoped(
    client: httpx.AsyncClient, ws: Workspace, other_ws: Workspace
) -> None:
    inv = (await invite(client, ws, email())).json()
    assert (await client.get(INV, headers=other_ws.headers())).json()["items"] == []
    gone = await client.delete(f"{INV}/{inv['id']}", headers=other_ws.headers())
    assert gone.status_code == 404


# ---------------------------------------------------------------- removing members


async def test_remove_member_ends_access_and_removes_them_at_the_provider(
    client: httpx.AsyncClient, ws: Workspace, directory: Directory
) -> None:
    ops = await add_member(client, ws, Role.OPERATIONS)
    r = await client.delete(f"{API}/workspace/members/{ops.membership_id}", headers=ws.headers())
    assert r.status_code == 204
    assert (await client.get(f"{API}/me", headers=ops.headers)).status_code == 403
    await directory.dispatch()
    assert directory.fake.removed == [(ws.org, ops.subject)]
    # Idempotent.
    again = await client.delete(
        f"{API}/workspace/members/{ops.membership_id}", headers=ws.headers()
    )
    assert again.status_code == 204


async def test_last_owner_is_protected(client: httpx.AsyncClient, ws: Workspace) -> None:
    rows = (await client.get(f"{API}/workspace/members", headers=ws.headers())).json()
    owner = next(m for m in rows if m["role"] == "owner")
    me = await client.delete(
        f"{API}/workspace/members/{owner['membership_id']}", headers=ws.headers()
    )
    assert me.status_code == 409
    assert me.json()["details"]["code"] == "remove_self"
    admin = await add_member(client, ws, Role.ADMIN)
    by_admin = await client.delete(
        f"{API}/workspace/members/{owner['membership_id']}", headers=admin.headers
    )
    assert by_admin.status_code == 403
    demote = await client.patch(
        f"{API}/workspace/members/{owner['membership_id']}",
        json={"role": "admin"},
        headers=ws.headers(),
    )
    assert demote.status_code == 409
    # With a second owner, one owner can remove the other.
    second = await add_member(client, ws, Role.OWNER)
    r = await client.delete(f"{API}/workspace/members/{second.membership_id}", headers=ws.headers())
    assert r.status_code == 204


async def test_remove_member_permissions_and_404(client: httpx.AsyncClient, ws: Workspace) -> None:
    finance = await add_member(client, ws, Role.FINANCE)
    viewer = await add_member(client, ws, Role.VIEWER)
    r = await client.delete(
        f"{API}/workspace/members/{viewer.membership_id}", headers=finance.headers
    )
    assert r.status_code == 403
    gone = await client.delete(f"{API}/workspace/members/{uuid.uuid4()}", headers=ws.headers())
    assert gone.status_code == 404
