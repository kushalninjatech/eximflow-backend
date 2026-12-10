"""Sign-up approval switch and creation (#713, ADR 0705): default off, set with an `ops_audit` row,
a new self-service workspace is active with its grant or pending without one, staff-provisioned
workspaces never pend, existing workspaces are untouched, the list filters, and only operators
(reviewers read only) reach the routes."""

from __future__ import annotations

from decimal import Decimal

import httpx
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from app.clients.auth.fake import FakeOrganizationDirectory
from app.core.ai_credits import CreditEntryKind
from app.core.platform_ops_constants import PLATFORM_TENANT_ID, OperatorRole, PlatformHold
from tests.integration.ai_credits.support import balance, entries
from tests.integration.billing.support import subscription
from tests.integration.conftest import Workspace, provision_workspace
from tests.integration.ops.conftest import PersonFactory, make_person, staff_org
from tests.integration.platform_holds.signup_support import (
    API,
    SIGNUPS,
    SWITCH,
    operator,
    ops_rows,
    set_switch,
    sign_up,
    switch_off,
    tenant_row,
)
from tests.integration.test_create_workspace_api import directory

__all__ = ["directory", "make_person", "staff_org", "switch_off"]

D = Decimal


async def test_switch_default_off_and_set(
    client: httpx.AsyncClient,
    api_sessions: async_sessionmaker[AsyncSession],
    staff_org: str,
    make_person: PersonFactory,
) -> None:
    op = await operator(make_person, staff_org)
    r = await client.get(SWITCH, headers=op.headers())
    assert r.status_code == 200, r.text
    assert r.json() == {"required": False, "updated_at": None, "updated_by_email": None}

    r = await client.put(SWITCH, headers=op.headers(), json={"required": True})
    assert r.status_code == 200, r.text
    on = r.json()
    assert on["required"] is True
    assert on["updated_at"] is not None
    assert on["updated_by_email"] == op.person.email
    assert (await client.get(SWITCH, headers=op.headers())).json() == on

    audit = await ops_rows(
        api_sessions, "signup_approval_required", "settings.signup_approval_changed"
    )
    assert [(a.actor_user_id, a.details) for a in audit] == [
        (op.person.user_id, {"required": True, "previous": False})
    ]
    off = await client.put(SWITCH, headers=op.headers(), json={"required": False})
    assert off.json()["required"] is False
    both = await ops_rows(api_sessions, "signup_approval_required", actor=op.person.user_id)
    assert [a.details["required"] for a in both] == [True, False]
    # A body that is not a boolean switch is refused.
    bad = await client.put(SWITCH, headers=op.headers(), json={"required": "maybe"})
    assert bad.status_code == 422


async def test_off_creates_active_with_grant(
    client: httpx.AsyncClient,
    api_sessions: async_sessionmaker[AsyncSession],
    directory: FakeOrganizationDirectory,
) -> None:
    signup = await sign_up(client, directory, api_sessions)
    assert (await tenant_row(api_sessions, signup.tenant_id)).platform_hold is None
    assert await balance(signup.workspace) == D(1500)
    me = await client.get(f"{API}/parties", headers=signup.headers())
    assert me.status_code == 200, me.text


async def test_on_creates_pending_without_grant(
    client: httpx.AsyncClient,
    api_sessions: async_sessionmaker[AsyncSession],
    directory: FakeOrganizationDirectory,
    staff_org: str,
    make_person: PersonFactory,
) -> None:
    op = await operator(make_person, staff_org)
    await set_switch(client, op, True)
    signup = await sign_up(client, directory, api_sessions)
    row = await tenant_row(api_sessions, signup.tenant_id)
    assert row.platform_hold == PlatformHold.PENDING_APPROVAL.value
    assert row.status == "active"
    assert row.platform_hold_at is not None
    # No plan and no grant: no subscription row, no credit entry.
    assert await subscription(signup.workspace) is None
    assert await entries(signup.workspace, CreditEntryKind.GRANT) == []
    assert await balance(signup.workspace) is None

    refused = await client.get(f"{API}/parties", headers=signup.headers())
    assert refused.status_code == 403
    assert refused.json()["details"]["code"] == "workspace_pending_approval"
    assert (await client.get(f"{API}/me", headers=signup.headers())).status_code == 200
    access = await client.get(f"{API}/workspace/access", headers=signup.headers())
    assert access.status_code == 200, access.text
    assert access.json()["hold"] == "pending_approval"


async def test_provisioned_never_pends(
    client: httpx.AsyncClient,
    api_sessions: async_sessionmaker[AsyncSession],
    staff_org: str,
    make_person: PersonFactory,
) -> None:
    op = await operator(make_person, staff_org)
    await set_switch(client, op, True)
    staffed = await provision_workspace(
        api_sessions, country="AE", currency="AED", early_access=True
    )
    assert (await tenant_row(api_sessions, staffed.tenant_id)).platform_hold is None
    assert await balance(staffed) == D(1500)
    listed = await client.get(f"{SIGNUPS}?status=all", headers=op.headers())
    assert str(staffed.tenant_id) not in {s["tenant_id"] for s in listed.json()}


async def test_flip_changes_no_existing_workspace(
    client: httpx.AsyncClient,
    api_sessions: async_sessionmaker[AsyncSession],
    directory: FakeOrganizationDirectory,
    staff_org: str,
    make_person: PersonFactory,
) -> None:
    op = await operator(make_person, staff_org)
    before = await sign_up(client, directory, api_sessions)
    await set_switch(client, op, True)
    pending = await sign_up(client, directory, api_sessions)
    await set_switch(client, op, False)
    assert (await tenant_row(api_sessions, before.tenant_id)).platform_hold is None
    assert (await tenant_row(api_sessions, pending.tenant_id)).platform_hold == "pending_approval"
    assert await balance(before.workspace) == D(1500)
    after = await sign_up(client, directory, api_sessions)
    assert (await tenant_row(api_sessions, after.tenant_id)).platform_hold is None


async def test_list_filters(
    client: httpx.AsyncClient,
    api_sessions: async_sessionmaker[AsyncSession],
    directory: FakeOrganizationDirectory,
    staff_org: str,
    make_person: PersonFactory,
) -> None:
    op = await operator(make_person, staff_org)
    active = await sign_up(client, directory, api_sessions)
    await set_switch(client, op, True)
    waiting = await sign_up(client, directory, api_sessions, country="ae", base_currency="aed")
    refused = await sign_up(client, directory, api_sessions)
    r = await client.post(
        f"{SIGNUPS}/{refused.tenant_id}/decline", headers=op.headers(), json={"reason": "Spam"}
    )
    assert r.status_code == 200, r.text

    mine = {str(s.tenant_id) for s in (active, waiting, refused)}  # the worker's database is shared

    async def ids(status: str | None) -> list[str]:
        url = f"{SIGNUPS}?limit=500" if status is None else f"{SIGNUPS}?status={status}&limit=500"
        got = await client.get(url, headers=op.headers())
        assert got.status_code == 200, got.text
        found = [s["tenant_id"] for s in got.json()]
        assert str(PLATFORM_TENANT_ID) not in found
        return [i for i in found if i in mine]

    assert await ids(None) == [str(waiting.tenant_id)]
    assert await ids("pending") == [str(waiting.tenant_id)]
    assert await ids("active") == [str(active.tenant_id)]
    assert await ids("declined") == [str(refused.tenant_id)]
    assert await ids("all") == [
        str(refused.tenant_id),
        str(waiting.tenant_id),
        str(active.tenant_id),
    ]

    (one,) = (await client.get(f"{SIGNUPS}?limit=1", headers=op.headers())).json()
    assert one["tenant_id"] == str(waiting.tenant_id)
    assert one["status"] == "pending"
    assert one["creator_email"] == waiting.email
    assert (one["country"], one["base_currency"]) == ("AE", "AED")
    assert (one["decided_at"], one["decision_note"], one["deletion_scheduled_for"]) == (None,) * 3
    declined = (
        await client.get(f"{SIGNUPS}?status=declined&limit=500", headers=op.headers())
    ).json()
    (gone,) = [s for s in declined if s["tenant_id"] == str(refused.tenant_id)]
    assert gone["decision_note"] == "Spam"
    assert gone["decided_at"] is not None
    assert gone["deletion_scheduled_for"] is not None
    assert (await client.get(f"{SIGNUPS}?limit=0", headers=op.headers())).status_code == 422
    assert (await client.get(f"{SIGNUPS}?status=nope", headers=op.headers())).status_code == 422


async def test_member_token_403(client: httpx.AsyncClient, ws: Workspace, staff_org: str) -> None:
    member = ws.headers()
    calls = [
        ("GET", SWITCH, None),
        ("PUT", SWITCH, {"required": True}),
        ("GET", SIGNUPS, None),
        ("POST", f"{SIGNUPS}/{ws.tenant_id}/approve", {}),
        ("POST", f"{SIGNUPS}/{ws.tenant_id}/decline", {"reason": "No"}),
    ]
    for method, url, payload in calls:
        r = await client.request(method, url, headers=member, json=payload)
        assert r.status_code == 403, (method, url, r.text)
        assert r.json()["details"]["code"] == "operator_only"


async def test_reviewer_cannot_write(
    client: httpx.AsyncClient,
    ws: Workspace,
    staff_org: str,
    make_person: PersonFactory,
) -> None:
    reviewer = await operator(make_person, staff_org, OperatorRole.REVIEWER)
    assert (await client.get(SWITCH, headers=reviewer.headers())).status_code == 200
    assert (await client.get(SIGNUPS, headers=reviewer.headers())).status_code == 200
    writes = [
        ("PUT", SWITCH, {"required": True}),
        ("POST", f"{SIGNUPS}/{ws.tenant_id}/approve", {}),
        ("POST", f"{SIGNUPS}/{ws.tenant_id}/decline", {"reason": "No"}),
    ]
    for method, url, payload in writes:
        r = await client.request(method, url, headers=reviewer.headers(), json=payload)
        assert r.status_code == 403, (method, url, r.text)
    assert (await client.get(SWITCH, headers=reviewer.headers())).json()["required"] is False
