"""Portal sign-in (ADR 0410 §5, #182): an outside person's Clerk token resolves to a portal session
in one workspace. First sign-in links the invitation by the verified email; afterwards only the
Clerk user id matches. Members and outside people never cross, audit rows say `external`,
`last_seen_at` moves at most every 15 minutes, and two workspaces' rows stay apart."""

from __future__ import annotations

import uuid
from dataclasses import dataclass
from datetime import timedelta
from typing import Any

import httpx
import pytest
from fastapi import FastAPI
from sqlalchemy import select, update

from app.api import ratelimits
from app.api.deps import get_auth, get_portal_directory
from app.clients.auth.base import DirectoryError, DirectoryUser, Principal
from app.clients.auth.fake import FakeAuthProvider, FakeOrganizationDirectory
from app.clients.ratelimit.fake import MemoryRateLimiter
from app.core import clock
from app.core.config import get_settings
from app.core.exceptions import UnauthorizedError
from app.core.platform_ops_constants import HOLD_ERROR_CODES, PlatformHold
from app.db.session import tenant_session
from app.models.audit import AuditLog, DomainEvent
from app.models.external_user import ExternalUser
from app.models.tenant import Tenant
from app.services.portal_session_service import PortalSessionService, email_cache
from app.services.workspace_hold_service import WorkspaceHoldService
from tests.integration.conftest import Workspace, WorkspaceFactory
from tests.integration.portals.support import (
    URL,
    Cast,
    cast,
    invite_body,
    match,
    selected,
    shipment,
    system_ctx,
)
from tests.integration.sales.support import ok, problem

ME = "/api/v1/portal/me"
PORTAL_PREFIX = "portal:"


class PortalAuth:
    """Clerk as the portal sees it: `portal:<subject>` is a verified token with no organization;
    every other token goes to the fake member provider as before."""

    def __init__(self) -> None:
        self._members = FakeAuthProvider()

    async def verify(self, bearer_token: str) -> Principal:
        if bearer_token.startswith(PORTAL_PREFIX):
            subject = bearer_token.removeprefix(PORTAL_PREFIX)
            if not subject:
                raise UnauthorizedError("invalid token")
            return Principal(provider="clerk", subject=subject, org_external_id=None)
        return await self._members.verify(bearer_token)


@dataclass
class Portal:
    directory: FakeOrganizationDirectory

    def person(self, email: str) -> str:
        """A Clerk user whose verified primary email is `email`; returns their subject."""
        subject = f"user_{uuid.uuid4().hex[:12]}"
        self.directory.users[subject] = DirectoryUser(subject=subject, email=email)
        return subject

    @staticmethod
    def headers(subject: str, workspace: uuid.UUID | None = None) -> dict[str, str]:
        h = {"Authorization": f"Bearer {PORTAL_PREFIX}{subject}"}
        if workspace is not None:
            h["X-Portal-Workspace"] = str(workspace)
        return h


@pytest.fixture
def portal(app: FastAPI) -> Portal:
    directory = FakeOrganizationDirectory()
    email_cache.clear()
    app.dependency_overrides[get_auth] = PortalAuth
    app.dependency_overrides[get_portal_directory] = lambda: directory
    return Portal(directory)


@pytest.fixture
async def c(client: httpx.AsyncClient, ws: Workspace) -> Cast:
    return await cast(client, ws)


async def invite(
    client: httpx.AsyncClient, ws: Workspace, party: str, kind: str = "cha", **kw: Any
) -> dict[str, Any]:
    r = await client.post(URL, json=invite_body(party, kind, **kw), headers=ws.headers())
    return await ok(r, 201)


async def row(ws: Workspace, external_user_id: str | uuid.UUID) -> ExternalUser:
    async with tenant_session(system_ctx(ws), ws.sessions) as s:
        found = await s.get(ExternalUser, uuid.UUID(str(external_user_id)))
        assert found is not None
        return found


async def me(
    client: httpx.AsyncClient, subject: str, workspace: uuid.UUID | None = None
) -> httpx.Response:
    return await client.get(ME, headers=Portal.headers(subject, workspace))


async def test_ac1_first_sign_in_links_and_me(
    client: httpx.AsyncClient, ws: Workspace, c: Cast, portal: Portal
) -> None:
    person = await invite(client, ws, c.cha)
    subject = portal.person(person["email"])
    assert (await row(ws, person["id"])).auth_subject is None

    body = await ok(await me(client, subject))
    assert set(body) == {"user", "party", "workspace", "capabilities"}
    assert body["user"] == {
        "id": person["id"],
        "name": "Ravi Synthetic",
        "email": person["email"],
        "kind": "cha",
        "language": "en",
    }
    assert body["party"]["id"] == c.cha
    assert body["party"]["name"].startswith("Harbourline CHA Synthetic")
    assert body["party"]["country"] == "IN"
    assert body["workspace"]["name"].startswith("Synthetic Exports")
    assert body["workspace"]["country"] == "IN"
    assert body["workspace"]["logo_url"] is None
    assert body["capabilities"] == {
        "shipments": True,
        "orders": False,
        "invoices": False,
        "purchase_orders": False,
        "upload_kinds": ["checklist", "shipping_bill", "other"],
        "milestone_codes": ["CUSTOMS_CLEARED", "GATE_IN"],
    }

    linked = await row(ws, person["id"])
    assert (linked.auth_subject, linked.status) == (subject, "active")
    assert linked.last_seen_at is not None
    # The member view shows the person active now.
    member_view = await ok(await client.get(f"{URL}/{person['id']}", headers=ws.headers()))
    assert member_view["status"] == "active"

    # Afterwards the Clerk user id alone matches: an email change at Clerk doesn't matter.
    portal.directory.users[subject] = DirectoryUser(subject=subject, email="new@elsewhere.example")
    lookups = len(portal.directory.lookups)
    assert (await ok(await me(client, subject)))["user"]["id"] == person["id"]
    assert len(portal.directory.lookups) == lookups  # no provider call once linked


async def test_capabilities_per_kind(
    client: httpx.AsyncClient, ws: Workspace, c: Cast, portal: Portal
) -> None:
    expected = {
        "forwarder": (c.forwarder, {"shipments": True, "orders": False, "purchase_orders": False}),
        "buyer": (c.buyer, {"shipments": True, "orders": True, "invoices": True}),
        "supplier": (c.supplier, {"shipments": False, "purchase_orders": True}),
    }
    for kind, (party, flags) in expected.items():
        person = await invite(client, ws, party, kind)
        caps = (await ok(await me(client, portal.person(person["email"]))))["capabilities"]
        assert {k: caps[k] for k in flags} == flags, kind
    supplier = await invite(client, ws, c.supplier, "supplier")
    caps = (await ok(await me(client, portal.person(supplier["email"]))))["capabilities"]
    assert caps["upload_kinds"] == ["coa", "packing_list", "other"]
    assert caps["milestone_codes"] == ["CARGO_READY"]


async def test_ac2_not_invited_suspended_no_token(
    client: httpx.AsyncClient, ws: Workspace, c: Cast, portal: Portal
) -> None:
    # No token, a refused token.
    problem(await client.get(ME), 401, "portal_sign_in_required")
    r = await client.get(ME, headers={"Authorization": f"Bearer {PORTAL_PREFIX}"})
    problem(r, 401, "portal_sign_in_required")
    r = await client.get(ME, headers={"Authorization": "Bearer not-a-token"})
    problem(r, 401, "portal_sign_in_required")

    # A Clerk user nobody invited; one the directory doesn't know at all.
    problem(await me(client, portal.person("nobody@nowhere.example")), 403, "portal_not_invited")
    problem(await me(client, "user_unknown_to_clerk"), 403, "portal_not_invited")

    # Suspended before ever signing in, then after; archived.
    early = await invite(client, ws, c.cha)
    r = await client.patch(
        f"{URL}/{early['id']}", json={"status": "suspended"}, headers={**ws.headers(), **match(1)}
    )
    await ok(r)
    problem(await me(client, portal.person(early["email"])), 403, "portal_access_suspended")

    person = await invite(client, ws, c.cha)
    subject = portal.person(person["email"])
    await ok(await me(client, subject))
    version = (await row(ws, person["id"])).version
    r = await client.patch(
        f"{URL}/{person['id']}",
        json={"status": "suspended"},
        headers={**ws.headers(), **match(version)},
    )
    await ok(r)
    problem(await me(client, subject), 403, "portal_access_suspended")
    problem(await me(client, subject, ws.tenant_id), 403, "portal_access_suspended")
    r = await client.delete(f"{URL}/{person['id']}", headers={**ws.headers(), **match(version + 1)})
    assert r.status_code == 204, r.text
    problem(await me(client, subject), 403, "portal_access_suspended")

    # An invitation that expired while `invited` opens nothing (ADR 0410 §5).
    stale = await invite(client, ws, c.cha)
    async with tenant_session(system_ctx(ws), ws.sessions) as s:
        await s.execute(
            update(ExternalUser)
            .where(ExternalUser.id == uuid.UUID(stale["id"]))
            .values(invite_expires_at=clock.now() - timedelta(minutes=1))
        )
    problem(await me(client, portal.person(stale["email"])), 403, "portal_not_invited")
    assert (await row(ws, stale["id"])).auth_subject is None


async def test_ac3_workspace_choice(
    client: httpx.AsyncClient,
    ws: Workspace,
    other_ws: Workspace,
    make_workspace: WorkspaceFactory,
    c: Cast,
    portal: Portal,
) -> None:
    email = f"ops-{uuid.uuid4().hex[:8]}@harbourline-cha.example"
    here = await invite(client, ws, c.cha, email=email)
    other_cast = await cast(client, other_ws)
    there = await invite(client, other_ws, other_cast.cha, email=email)
    subject = portal.person(email)

    r = problem(await me(client, subject), 409, "portal_workspace_required")
    listed = {w["id"] for w in r["details"]["workspaces"]}
    assert listed == {str(ws.tenant_id), str(other_ws.tenant_id)}
    assert all(w["name"].startswith("Synthetic Exports") for w in r["details"]["workspaces"])

    body = await ok(await me(client, subject, other_ws.tenant_id))
    assert body["user"]["id"] == there["id"]
    assert body["party"]["id"] == other_cast.cha
    assert body["workspace"]["country"] == "DE"
    body = await ok(await me(client, subject, ws.tenant_id))
    assert body["user"]["id"] == here["id"]

    # Linked in both now: still a choice to make without the header.
    problem(await me(client, subject), 409, "portal_workspace_required")
    # A workspace they aren't linked to, and a header that isn't a workspace id.
    stranger = await make_workspace()
    problem(await me(client, subject, stranger.tenant_id), 403, "portal_not_invited")
    r = await client.get(
        ME, headers={**Portal.headers(subject), "X-Portal-Workspace": "not-a-uuid"}
    )
    problem(r, 403, "portal_not_invited")

    # Suspended in one workspace: the other is the one live link, used without the header.
    version = (await row(other_ws, there["id"])).version
    r = await client.patch(
        f"{URL}/{there['id']}",
        json={"status": "suspended"},
        headers={**other_ws.headers(), **match(version)},
    )
    await ok(r)
    assert (await ok(await me(client, subject)))["user"]["id"] == here["id"]
    problem(await me(client, subject, other_ws.tenant_id), 403, "portal_access_suspended")


async def test_ac4_members_and_outsiders_stay_apart(
    client: httpx.AsyncClient, ws: Workspace, c: Cast, portal: Portal
) -> None:
    # A member's token on the portal (it carries an organization; no outside person).
    problem(await client.get(ME, headers=ws.headers()), 403, "portal_not_invited")
    person = await invite(client, ws, c.cha)
    # Still refused once the workspace has outside people.
    problem(await client.get(ME, headers=ws.headers()), 403, "portal_not_invited")

    # An outside person's token on a member route: refused exactly as any token without a
    # workspace is today (`get_current_user`, ADR 0410 §1).
    subject = portal.person(person["email"])
    await ok(await me(client, subject))
    r = await client.get("/api/v1/shipments", headers=Portal.headers(subject))
    assert r.status_code == 403, r.text
    assert r.json()["detail"] == "Choose a workspace to continue."
    r = await client.get("/api/v1/shipments", headers=Portal.headers(subject, ws.tenant_id))
    assert r.status_code == 403, r.text


async def test_ac5_audit_actor_external(
    client: httpx.AsyncClient, ws: Workspace, c: Cast, portal: Portal
) -> None:
    person = await invite(client, ws, c.cha)
    await ok(await me(client, portal.person(person["email"])))
    subject_id = uuid.UUID(person["id"])
    async with tenant_session(system_ctx(ws), ws.sessions) as s:
        audits = (
            await s.execute(
                select(AuditLog.action, AuditLog.actor_type, AuditLog.actor_id)
                .where(AuditLog.subject_type == "external_user", AuditLog.subject_id == subject_id)
                .order_by(AuditLog.created_at)
            )
        ).all()
        events = (
            await s.execute(
                select(DomainEvent.type, DomainEvent.actor_type, DomainEvent.actor_id)
                .where(
                    DomainEvent.subject_type == "external_user",
                    DomainEvent.subject_id == subject_id,
                )
                .order_by(DomainEvent.created_at)
            )
        ).all()
    # The member's invitation, then the person's own first sign-in.
    assert [a.actor_type for a in audits] == ["human", "external"]
    assert (audits[-1].action, audits[-1].actor_id) == ("update", subject_id)
    assert [(e.type, e.actor_type) for e in events] == [
        ("external_user.invited", "human"),
        ("external_user.activated", "external"),
    ]
    assert events[-1].actor_id == subject_id


async def test_ac6_last_seen_throttled(
    client: httpx.AsyncClient, ws: Workspace, c: Cast, portal: Portal
) -> None:
    person = await invite(client, ws, c.cha)
    subject = portal.person(person["email"])
    start = clock.now().replace(microsecond=0)

    async def seen_at(offset_minutes: int) -> tuple[Any, int]:
        with clock.frozen_at(start + timedelta(minutes=offset_minutes)):
            await ok(await me(client, subject))
        stored = await row(ws, person["id"])
        return stored.last_seen_at, stored.version

    first, version = await seen_at(0)
    assert first == start
    assert await seen_at(5) == (start, version)
    assert await seen_at(14) == (start, version)
    # 15 minutes on: written once, without a new version (not a member's change).
    assert await seen_at(15) == (start + timedelta(minutes=15), version)
    assert await seen_at(29) == (start + timedelta(minutes=15), version)
    assert await seen_at(31) == (start + timedelta(minutes=31), version)


async def test_ac7_tenant_isolation(
    client: httpx.AsyncClient,
    ws: Workspace,
    other_ws: Workspace,
    c: Cast,
    portal: Portal,
) -> None:
    email = f"ops-{uuid.uuid4().hex[:8]}@harbourline-cha.example"
    a = await invite(client, ws, c.cha, email=email)
    other_cast = await cast(client, other_ws)
    b = await invite(client, other_ws, other_cast.cha, email=email)
    subject = portal.person(email)

    body = await ok(await me(client, subject, ws.tenant_id))
    assert (body["user"]["id"], body["party"]["id"]) == (a["id"], c.cha)
    # Linking in A leaves B's row untouched: separate links per workspace.
    assert (await row(ws, a["id"])).auth_subject == subject
    untouched = await row(other_ws, b["id"])
    assert (untouched.auth_subject, untouched.status) == (None, "invited")

    # Another Clerk user with the same verified address can't take A's linked row, and its
    # session for B is B's alone.
    intruder = portal.person(email)
    problem(await me(client, intruder, ws.tenant_id), 403, "portal_not_invited")
    body = await ok(await me(client, intruder, other_ws.tenant_id))
    assert (body["user"]["id"], body["party"]["id"]) == (b["id"], other_cast.cha)
    assert body["workspace"]["country"] == "DE"
    # Now B belongs to the intruder's Clerk user; the first person still reaches only A.
    assert (await ok(await me(client, subject)))["user"]["id"] == a["id"]
    problem(await me(client, subject, other_ws.tenant_id), 403, "portal_not_invited")


async def test_selected_access_carries_the_grants(
    client: httpx.AsyncClient, ws: Workspace, c: Cast, portal: Portal
) -> None:
    granted = await shipment(client, ws, c.buyer, cha_id=c.cha)
    await shipment(client, ws, c.buyer, cha_id=c.cha)  # same party, not granted
    person = await invite(client, ws, c.cha, access=selected([granted]))
    subject = portal.person(person["email"])
    session = await PortalSessionService(ws.sessions, portal.directory).resolve(
        Principal(provider="clerk", subject=subject, org_external_id=None)
    )
    assert session.tenant_id == ws.tenant_id
    assert session.external_user_id == uuid.UUID(person["id"])
    assert session.party_id == uuid.UUID(c.cha)
    assert session.access_mode == "selected"
    assert session.shipment_ids == frozenset({uuid.UUID(granted)})
    assert session.purchase_order_ids == frozenset()

    everything = await invite(client, ws, c.cha)
    session = await PortalSessionService(ws.sessions, portal.directory).resolve(
        Principal(
            provider="clerk", subject=portal.person(everything["email"]), org_external_id=None
        )
    )
    assert (session.access_mode, session.shipment_ids) == ("all_for_party", frozenset())


# ---------------------------------------------------------------- review fixes


async def _set_status(ws: Workspace, status: str) -> None:
    async with tenant_session(system_ctx(ws), ws.sessions) as s:
        await s.execute(update(Tenant).where(Tenant.id == ws.tenant_id).values(status=status))


async def test_suspended_workspace_opens_no_portal_session(
    client: httpx.AsyncClient, ws: Workspace, c: Cast, portal: Portal
) -> None:
    linked = await invite(client, ws, c.cha)
    subject = portal.person(linked["email"])
    await ok(await me(client, subject))
    fresh = await invite(client, ws, c.cha)
    await _set_status(ws, "suspended")
    try:
        problem(await me(client, subject), 403, "portal_access_suspended")
        problem(await me(client, subject, ws.tenant_id), 403, "portal_access_suspended")
        # First sign-in into a suspended workspace links nothing.
        problem(await me(client, portal.person(fresh["email"])), 403, "portal_access_suspended")
        assert (await row(ws, fresh["id"])).auth_subject is None
    finally:
        await _set_status(ws, "active")
    await ok(await me(client, subject))


async def test_held_workspace_opens_no_portal_session(
    client: httpx.AsyncClient,
    ws: Workspace,
    other_ws: Workspace,
    c: Cast,
    portal: Portal,
) -> None:
    email = f"ops-{uuid.uuid4().hex[:8]}@harbourline-cha.example"
    here = await invite(client, ws, c.cha, email=email)
    there = await invite(client, other_ws, (await cast(client, other_ws)).cha, email=email)
    subject = portal.person(email)
    await WorkspaceHoldService(ws.sessions).hold(
        ws.tenant_id, PlatformHold.SUSPENDED, reason=None, actor_label="Synthetic operator"
    )
    code = HOLD_ERROR_CODES[PlatformHold.SUSPENDED]
    problem(await me(client, subject, ws.tenant_id), 403, code)
    assert (await row(ws, here["id"])).auth_subject is None
    # The held workspace drops out of the choice: the other one opens without the header.
    assert (await ok(await me(client, subject)))["user"]["id"] == there["id"]
    await WorkspaceHoldService(other_ws.sessions).hold(
        other_ws.tenant_id, PlatformHold.DECLINED, reason=None, actor_label="Synthetic operator"
    )
    problem(await me(client, subject), 403)


async def test_open_invitations_join_the_choice(
    client: httpx.AsyncClient,
    ws: Workspace,
    other_ws: Workspace,
    c: Cast,
    portal: Portal,
) -> None:
    email = f"ops-{uuid.uuid4().hex[:8]}@harbourline-cha.example"
    await invite(client, ws, c.cha, email=email)
    subject = portal.person(email)
    await ok(await me(client, subject))  # linked in A
    there = await invite(client, other_ws, (await cast(client, other_ws)).cha, email=email)
    # Invited by B afterwards: B is in the choice without the header.
    r = problem(await me(client, subject), 409, "portal_workspace_required")
    assert {w["id"] for w in r["details"]["workspaces"]} == {
        str(ws.tenant_id),
        str(other_ws.tenant_id),
    }
    assert (await ok(await me(client, subject, other_ws.tenant_id)))["user"]["id"] == there["id"]


async def test_refusals_are_rate_limited(
    app: FastAPI,
    client: httpx.AsyncClient,
    ws: Workspace,
    portal: Portal,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    real = get_settings()
    monkeypatch.setattr(
        ratelimits,
        "get_settings",
        lambda: real.model_copy(update={"http_rate_limits": True, "auth_failures_per_minute": 3}),
    )
    limiter = MemoryRateLimiter()
    app.dependency_overrides[ratelimits.get_request_rate_limiter] = lambda: limiter
    stranger = portal.person("nobody@nowhere.example")
    api_key = {"Authorization": "Bearer efk_" + "a" * 16 + "." + "B" * 43}
    problem(await client.get(ME, headers=api_key), 403, "portal_not_invited")
    problem(await me(client, stranger), 403, "portal_not_invited")
    problem(await client.get(ME, headers=ws.headers()), 403, "portal_not_invited")
    r = await me(client, stranger)
    assert r.status_code == 429, r.text
    # The provider was asked once: "no invitation at this address" is remembered.
    assert portal.directory.lookups.count(("user", stranger)) == 1


async def test_directory_failure_is_503_and_retryable(
    client: httpx.AsyncClient, ws: Workspace, c: Cast, portal: Portal
) -> None:
    person = await invite(client, ws, c.cha)
    subject = portal.person(person["email"])
    portal.directory.fail_next = DirectoryError("Clerk unreachable", retryable=True)
    problem(await me(client, subject), 503, "portal_sign_in_unavailable")
    assert (await row(ws, person["id"])).auth_subject is None
    # Failures aren't remembered: the next request links.
    assert (await ok(await me(client, subject)))["user"]["id"] == person["id"]
