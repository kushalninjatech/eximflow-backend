"""Just-in-time provisioning end to end (ADR 0262): the first request after sign-up works before
Clerk's webhooks arrive, converges with them, and changes nothing for other providers.

The token verifier is replaced by a stub that reports the provider named in the token
(`<provider>:<org>:<subject>`), standing in for a verified Clerk (or OIDC) token; the directory is
the fake, seeded with what Clerk's Backend API would answer.
"""

from __future__ import annotations

import asyncio
import base64
import json
import time
import uuid
from collections.abc import Iterator
from datetime import timedelta
from typing import Any

import httpx
import pytest
from fastapi import FastAPI
from pydantic import SecretStr
from sqlalchemy import func, select

from app.api.deps import get_auth
from app.clients.auth.base import DirectoryError, DirectoryMembership, DirectoryUser, Principal
from app.clients.auth.fake import FakeAuthProvider, FakeOrganizationDirectory
from app.core import clock
from app.core.config import get_settings
from app.core.constants import ActorType
from app.core.exceptions import UnauthorizedError
from app.core.tenancy import TenantContext
from app.core.usage_limits import LimitMode
from app.core.webhook_signing import sign, svix_key
from app.db.session import SessionMaker, system_session, tenant_session
from app.models.audit import AuditLog
from app.models.invitation import Invitation
from app.models.membership import Membership
from app.models.tenant import Tenant
from app.models.user import AuthIdentity, User
from app.services import auth_service
from app.services.clerk_sync_service import ClerkSyncService, ensure_user
from tests.integration.conftest import Workspace
from tests.integration.seat_cap_support import set_seat_cap

ME = "/api/v1/me"
CLERK_URL = "/api/v1/webhooks/clerk"
WEBHOOK_SECRET = "whsec_" + base64.b64encode(b"clerk-jit-integration-secret-0123").decode()
NOT_SET_UP = "This account isn't set up yet."
NO_ACCESS = "You don't have access to this workspace."
REAL_JIT_DIRECTORY = auth_service.jit_directory


class StubVerifier:
    """A verified token's principal: `<provider>:<org>:<subject>`, or a `fake:` token."""

    async def verify(self, bearer_token: str) -> Principal:
        provider, _, rest = bearer_token.partition(":")
        if provider == "fake":
            return await FakeAuthProvider().verify(bearer_token)
        org, _, subject = rest.partition(":")
        if provider not in ("clerk", "oidc") or not org or not subject:
            raise UnauthorizedError("invalid token")
        return Principal(provider=provider, subject=subject, org_external_id=org)


@pytest.fixture
def directory(app: FastAPI, monkeypatch: pytest.MonkeyPatch) -> Iterator[FakeOrganizationDirectory]:
    """The configured Clerk directory, verified Clerk tokens, and webhooks signed for Clerk
    (`AUTH_PROVIDER=clerk`: the webhook links identities under the same provider)."""
    fake = FakeOrganizationDirectory()
    settings = get_settings()
    monkeypatch.setattr(settings, "auth_provider", "clerk")
    monkeypatch.setattr(settings, "auth_webhook_secret", SecretStr(WEBHOOK_SECRET))
    monkeypatch.setattr(auth_service, "jit_directory", lambda settings=None: fake)
    app.dependency_overrides[get_auth] = StubVerifier
    auth_service.negative_cache.clear()
    yield fake
    auth_service.negative_cache.clear()


def token(org: str, subject: str, provider: str = "clerk") -> dict[str, str]:
    return {"Authorization": f"Bearer {provider}:{org}:{subject}"}


def new_subject() -> str:
    return f"user_{uuid.uuid4().hex[:12]}"


def seed(
    directory: FakeOrganizationDirectory,
    org: str,
    subject: str,
    *,
    role: str = "org:member",
    created_by: str | None = "user_someone_else",
) -> str:
    email = f"{subject}@example.test"
    directory.users[subject] = DirectoryUser(
        subject=subject, email=email, first_name="Asha", last_name="Rao"
    )
    directory.memberships[(org, subject)] = DirectoryMembership(
        org_external_id=org, user_subject=subject, role=role, org_created_by=created_by
    )
    return email


async def identities(sessions: SessionMaker, subject: str) -> list[AuthIdentity]:
    async with system_session(sessions) as s:
        stmt = select(AuthIdentity).where(AuthIdentity.subject == subject)
        return list((await s.execute(stmt)).scalars())


async def user_count(sessions: SessionMaker, email: str) -> int:
    async with system_session(sessions) as s:
        stmt = select(func.count()).select_from(User).where(User.email == email)
        return int((await s.execute(stmt)).scalar_one())


async def memberships(
    sessions: SessionMaker, tenant_id: uuid.UUID, user_id: uuid.UUID
) -> list[Membership]:
    ctx = TenantContext(tenant_id=tenant_id, actor_type=ActorType.SYSTEM)
    async with tenant_session(ctx, sessions) as s:
        stmt = select(Membership).where(Membership.user_id == user_id)
        return list((await s.execute(stmt)).scalars())


async def membership_audit(sessions: SessionMaker, tenant_id: uuid.UUID) -> list[AuditLog]:
    ctx = TenantContext(tenant_id=tenant_id, actor_type=ActorType.SYSTEM)
    async with tenant_session(ctx, sessions) as s:
        # In the order they were written: without ORDER BY the partitioned table may return
        # them in any order (#719).
        stmt = (
            select(AuditLog)
            .where(AuditLog.subject_type == "membership")
            .order_by(AuditLog.created_at, AuditLog.id)
        )
        return list((await s.execute(stmt)).scalars())


async def link_identity(sessions: SessionMaker, subject: str, provider: str = "clerk") -> uuid.UUID:
    """The `user.created` webhook already arrived: the user and identity exist, no membership."""
    return await ensure_user(
        sessions,
        provider=provider,
        subject=subject,
        email=f"{subject}@example.test",
        name="Asha Rao",
        update=False,
    )


def webhook(event_type: str, data: dict[str, Any]) -> tuple[bytes, dict[str, str]]:
    body = json.dumps({"type": event_type, "object": "event", "data": data}).encode()
    ts, mid = str(int(time.time())), f"msg_{uuid.uuid4().hex[:12]}"
    sig = sign(svix_key(WEBHOOK_SECRET), mid, ts, body)
    return body, {"svix-id": mid, "svix-timestamp": ts, "svix-signature": f"v1,{sig}"}


async def all_memberships(sessions: SessionMaker, tenant_id: uuid.UUID) -> list[Membership]:
    ctx = TenantContext(tenant_id=tenant_id, actor_type=ActorType.SYSTEM)
    async with tenant_session(ctx, sessions) as s:
        return list((await s.execute(select(Membership))).scalars())


async def new_org_without_owner(sessions: SessionMaker, creator: str) -> tuple[str, uuid.UUID]:
    """`organization.created` arrived (the tenant exists, nobody is a member yet)."""
    org_id = f"org_{uuid.uuid4().hex[:10]}"
    data = {
        "id": org_id,
        "name": "Synthetic Traders",
        "created_by": creator,
        "public_metadata": {"country": "IN", "base_currency": "INR"},
    }
    assert await ClerkSyncService(sessions, get_settings()).handle("organization.created", data)
    async with system_session(sessions) as s:
        found = await s.execute(select(Tenant.id).where(Tenant.external_org_id == org_id))
        return org_id, found.scalar_one()


# ---------------------------------------------------------------- AC1


async def test_ac1_user_created_on_first_request(
    client: httpx.AsyncClient, ws: Workspace, directory: FakeOrganizationDirectory
) -> None:
    subject = new_subject()
    email = seed(directory, ws.org, subject)

    r = await client.get(ME, headers=token(ws.org, subject))
    assert r.status_code == 200, r.text
    body = r.json()
    assert body["email"] == email
    assert body["role"] == "viewer"  # no invitation, not the creator
    assert body["tenant"]["id"] == str(ws.tenant_id)
    (identity,) = await identities(ws.sessions, subject)
    assert identity.provider == "clerk"
    assert str(identity.user_id) == body["user_id"]
    assert await user_count(ws.sessions, email) == 1
    assert directory.lookups == [("user", subject), ("membership", ws.org, subject)]

    # From now on the rows exist: no more provider calls.
    again = await client.get(ME, headers=token(ws.org, subject))
    assert again.status_code == 200
    assert again.json()["user_id"] == body["user_id"]
    assert len(directory.lookups) == 2


async def test_ac1_existing_user_with_the_same_email_is_linked_not_duplicated(
    client: httpx.AsyncClient, ws: Workspace, directory: FakeOrganizationDirectory
) -> None:
    # A person already known by email (e.g. a member of another workspace) signs in with Clerk.
    known = new_subject()
    user_id = await link_identity(ws.sessions, known, provider="fake")
    subject = new_subject()
    directory.users[subject] = DirectoryUser(subject=subject, email=f"{known}@example.test")
    directory.memberships[(ws.org, subject)] = DirectoryMembership(
        org_external_id=ws.org, user_subject=subject, role="org:member"
    )
    r = await client.get(ME, headers=token(ws.org, subject))
    assert r.status_code == 200, r.text
    assert r.json()["user_id"] == str(user_id)
    assert await user_count(ws.sessions, f"{known}@example.test") == 1


# ---------------------------------------------------------------- AC2


async def test_ac2_membership_created_with_mapped_role(
    client: httpx.AsyncClient, ws: Workspace, directory: FakeOrganizationDirectory
) -> None:
    subject = new_subject()
    email = f"{subject}@example.test"
    invited = await client.post(
        "/api/v1/workspace/invitations",
        json={"email": email, "role": "purchasing"},
        headers=ws.headers(),
    )
    assert invited.status_code == 201, invited.text
    user_id = await link_identity(ws.sessions, subject)
    # Clerk says `org:admin`; our role comes from the invitation, as the webhook decides.
    directory.memberships[(ws.org, subject)] = DirectoryMembership(
        org_external_id=ws.org, user_subject=subject, role="org:admin"
    )
    before = len(await membership_audit(ws.sessions, ws.tenant_id))

    r = await client.get(ME, headers=token(ws.org, subject))
    assert r.status_code == 200, r.text
    assert r.json()["role"] == "purchasing"
    assert directory.lookups == [("membership", ws.org, subject)]  # the identity existed
    (membership,) = await memberships(ws.sessions, ws.tenant_id, user_id)
    assert (membership.role, membership.status) == ("purchasing", "active")
    ctx = TenantContext(tenant_id=ws.tenant_id, actor_type=ActorType.SYSTEM)
    async with tenant_session(ctx, ws.sessions) as s:
        invitation = (
            await s.execute(
                select(Invitation).where(Invitation.id == uuid.UUID(invited.json()["id"]))
            )
        ).scalar_one()
        assert (invitation.status, invitation.membership_id) == ("accepted", membership.id)
    audits = await membership_audit(ws.sessions, ws.tenant_id)
    assert len(audits) == before + 1
    assert audits[-1].subject_id == membership.id
    assert audits[-1].summary == f"{email} joined as Purchasing"


async def test_seat_cap_pause_refuses_the_jit_join(
    client: httpx.AsyncClient, ws: Workspace, directory: FakeOrganizationDirectory
) -> None:
    """#809: `_provision_membership` goes through the seat check; no membership is created."""
    await set_seat_cap(ws.sessions, ws.tenant_id, 1, LimitMode.PAUSE)
    subject = new_subject()
    seed(directory, ws.org, subject, role="org:admin", created_by=ws.owner_subject)
    r = await client.get(ME, headers=token(ws.org, subject))
    assert r.status_code == 409, r.text
    assert r.json()["details"]["code"] == "seat_limit_reached"
    joined = {m.user_id for m in await all_memberships(ws.sessions, ws.tenant_id)}
    assert not joined & {i.user_id for i in await identities(ws.sessions, subject)}


async def test_ac2_without_invitation_clerk_admin_still_joins_as_viewer(
    client: httpx.AsyncClient, ws: Workspace, directory: FakeOrganizationDirectory
) -> None:
    subject = new_subject()
    seed(directory, ws.org, subject, role="org:admin", created_by=ws.owner_subject)
    r = await client.get(ME, headers=token(ws.org, subject))
    assert r.status_code == 200, r.text
    assert r.json()["role"] == "viewer"  # Clerk roles never become ours (ADR 0009)
    audits = await membership_audit(ws.sessions, ws.tenant_id)
    assert audits[-1].summary == "Member added as viewer"


async def test_ac2_creator_of_a_workspace_without_owner_becomes_owner(
    client: httpx.AsyncClient, api_sessions: SessionMaker, directory: FakeOrganizationDirectory
) -> None:
    creator, joiner = new_subject(), new_subject()
    org_id, tenant_id = await new_org_without_owner(api_sessions, creator)
    seed(directory, org_id, creator, role="org:admin", created_by=creator)
    seed(directory, org_id, joiner, role="org:admin", created_by=creator)

    first = await client.get(ME, headers=token(org_id, creator))
    assert first.status_code == 200, first.text
    assert first.json()["role"] == "owner"
    second = await client.get(ME, headers=token(org_id, joiner))
    assert second.status_code == 200, second.text
    assert second.json()["role"] == "viewer"
    summaries = [a.summary for a in await membership_audit(api_sessions, tenant_id)]
    assert summaries == ["Member added as owner", "Member added as viewer"]


async def test_ac2_revoked_invitation_joins_without_access(
    client: httpx.AsyncClient, ws: Workspace, directory: FakeOrganizationDirectory
) -> None:
    subject = new_subject()
    email = f"{subject}@example.test"
    inv = await client.post(
        "/api/v1/workspace/invitations",
        json={"email": email, "role": "finance"},
        headers=ws.headers(),
    )
    revoked = await client.delete(
        f"/api/v1/workspace/invitations/{inv.json()['id']}", headers=ws.headers()
    )
    assert revoked.status_code == 200
    user_id = await link_identity(ws.sessions, subject)
    seed(directory, ws.org, subject)
    r = await client.get(ME, headers=token(ws.org, subject))
    assert r.status_code == 403
    assert r.json()["detail"] == NO_ACCESS
    (membership,) = await memberships(ws.sessions, ws.tenant_id, user_id)
    assert membership.status == "disabled"


async def test_ac2_removed_member_is_never_re_enabled(
    client: httpx.AsyncClient, ws: Workspace, directory: FakeOrganizationDirectory
) -> None:
    subject = new_subject()
    seed(directory, ws.org, subject)
    assert (await client.get(ME, headers=token(ws.org, subject))).status_code == 200
    members = (await client.get("/api/v1/workspace/members", headers=ws.headers())).json()
    mine = next(m for m in members if m["email"] == f"{subject}@example.test")
    patched = await client.patch(
        f"/api/v1/workspace/members/{mine['membership_id']}",
        json={"status": "disabled"},
        headers=ws.headers(),
    )
    assert patched.status_code == 200, patched.text
    lookups = len(directory.lookups)
    r = await client.get(ME, headers=token(ws.org, subject))
    assert r.status_code == 403
    assert r.json()["detail"] == NO_ACCESS
    assert len(directory.lookups) == lookups  # a disabled membership is not "missing"


# ---------------------------------------------------------------- AC3


async def test_ac3_webhook_after_jit_is_noop(
    client: httpx.AsyncClient, ws: Workspace, directory: FakeOrganizationDirectory
) -> None:
    subject = new_subject()
    email = seed(directory, ws.org, subject)
    me = await client.get(ME, headers=token(ws.org, subject))
    assert me.status_code == 200, me.text
    user_id = uuid.UUID(me.json()["user_id"])
    audits = len(await membership_audit(ws.sessions, ws.tenant_id))

    # t=40: Clerk's webhooks for the same user and membership finally arrive.
    user_event = {
        "id": subject,
        "email_addresses": [{"id": "idn_1", "email_address": email}],
        "primary_email_address_id": "idn_1",
        "first_name": "Asha",
        "last_name": "Rao",
    }
    member_event = {
        "id": "orgmem_1",
        "role": "org:member",
        "organization": {"id": ws.org, "name": "Synthetic Exports", "created_by": "user_x"},
        "public_user_data": {"user_id": subject, "identifier": email, "first_name": "Asha"},
    }
    for event_type, data in (
        ("user.created", user_event),
        ("organizationMembership.created", member_event),
    ):
        body, headers = webhook(event_type, data)
        r = await client.post(CLERK_URL, content=body, headers=headers)
        assert r.status_code == 200, r.text
        assert r.json() == {"status": "processed"}

    assert len(await identities(ws.sessions, subject)) == 1
    assert await user_count(ws.sessions, email) == 1
    (membership,) = await memberships(ws.sessions, ws.tenant_id, user_id)
    assert (membership.role, membership.status) == ("viewer", "active")
    assert len(await membership_audit(ws.sessions, ws.tenant_id)) == audits  # nothing changed
    assert (await client.get(ME, headers=token(ws.org, subject))).json()["user_id"] == str(user_id)


async def test_ac3_jit_after_webhook_user_reuses_the_rows(
    client: httpx.AsyncClient, ws: Workspace, directory: FakeOrganizationDirectory
) -> None:
    subject = new_subject()
    email = f"{subject}@example.test"
    body, headers = webhook(
        "user.created",
        {
            "id": subject,
            "email_addresses": [{"id": "idn_1", "email_address": email}],
            "primary_email_address_id": "idn_1",
        },
    )
    assert (await client.post(CLERK_URL, content=body, headers=headers)).status_code == 200
    seed(directory, ws.org, subject)
    assert (await client.get(ME, headers=token(ws.org, subject))).status_code == 200
    assert len(await identities(ws.sessions, subject)) == 1
    assert await user_count(ws.sessions, email) == 1
    assert directory.lookups == [("membership", ws.org, subject)]


# ---------------------------------------------------------------- parallel first requests


class RacingDirectory(FakeOrganizationDirectory):
    """Holds every lookup until `parties` requests are waiting, so parallel first requests all
    find the rows missing before any of them writes (the worst case for the unique keys)."""

    def __init__(self, parties: int) -> None:
        super().__init__()
        self._barrier = asyncio.Barrier(parties)

    async def get_user(self, user_subject: str) -> DirectoryUser | None:
        found = await super().get_user(user_subject)
        async with asyncio.timeout(10):
            await self._barrier.wait()
        return found

    async def get_membership(
        self, org_external_id: str, user_subject: str
    ) -> DirectoryMembership | None:
        found = await super().get_membership(org_external_id, user_subject)
        async with asyncio.timeout(10):
            await self._barrier.wait()
        return found


async def test_parallel_first_requests_all_succeed_with_one_set_of_rows(
    client: httpx.AsyncClient,
    ws: Workspace,
    directory: FakeOrganizationDirectory,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    # A freshly signed-up app fires /me and other calls at once: every one answers 200.
    racing = RacingDirectory(parties=3)
    monkeypatch.setattr(auth_service, "jit_directory", lambda settings=None: racing)
    subject = new_subject()
    email = seed(racing, ws.org, subject)
    before = len(await membership_audit(ws.sessions, ws.tenant_id))

    answers = await asyncio.gather(
        *(client.get(ME, headers=token(ws.org, subject)) for _ in range(3))
    )
    assert [r.status_code for r in answers] == [200, 200, 200], [r.text for r in answers]
    assert len({r.json()["user_id"] for r in answers}) == 1
    assert racing.lookups.count(("user", subject)) == 3  # all three really raced
    assert racing.lookups.count(("membership", ws.org, subject)) == 3
    (identity,) = await identities(ws.sessions, subject)
    assert await user_count(ws.sessions, email) == 1
    assert len(await memberships(ws.sessions, ws.tenant_id, identity.user_id)) == 1
    assert len(await membership_audit(ws.sessions, ws.tenant_id)) == before + 1


# ---------------------------------------------------------------- AC4


async def test_ac4_negative_cache_and_errors(
    client: httpx.AsyncClient, ws: Workspace, directory: FakeOrganizationDirectory
) -> None:
    # No such user at Clerk: today's 401, asked once per minute.
    nobody = new_subject()
    for _ in range(2):
        r = await client.get(ME, headers=token(ws.org, nobody))
        assert r.status_code == 401
        assert r.json()["detail"] == NOT_SET_UP
    assert directory.lookups == [("user", nobody)]
    assert await identities(ws.sessions, nobody) == []

    # Clerk down or timing out: the same 401, logged, never a 500; also remembered.
    down = new_subject()
    seed(directory, ws.org, down)
    directory.fail_next = DirectoryError("clerk unreachable: ReadTimeout", retryable=True)
    for _ in range(2):
        r = await client.get(ME, headers=token(ws.org, down))
        assert r.status_code == 401
        assert r.json()["detail"] == NOT_SET_UP
    assert directory.lookups.count(("user", down)) == 1

    # Identity known, no membership at Clerk: today's 403, asked once.
    stranger = new_subject()
    await link_identity(ws.sessions, stranger)
    for _ in range(2):
        r = await client.get(ME, headers=token(ws.org, stranger))
        assert r.status_code == 403
        assert r.json()["detail"] == NO_ACCESS
    assert directory.lookups.count(("membership", ws.org, stranger)) == 1

    # Membership lookup fails (5xx): the same 403, remembered.
    flaky = new_subject()
    user_id = await link_identity(ws.sessions, flaky)
    seed(directory, ws.org, flaky)
    directory.fail_next = DirectoryError("clerk 503", retryable=True)
    for _ in range(2):
        r = await client.get(ME, headers=token(ws.org, flaky))
        assert r.status_code == 403
        assert r.json()["detail"] == NO_ACCESS
    assert directory.lookups.count(("membership", ws.org, flaky)) == 1
    assert await memberships(ws.sessions, ws.tenant_id, user_id) == []

    # After the minute the provider is asked again (and now answers).
    auth_service.negative_cache.clear()
    assert (await client.get(ME, headers=token(ws.org, flaky))).status_code == 200
    assert directory.lookups.count(("membership", ws.org, flaky)) == 2


async def test_ac4_the_minute_runs_on_the_clock(
    client: httpx.AsyncClient, ws: Workspace, directory: FakeOrganizationDirectory
) -> None:
    # The same memory end to end, expiring by time alone (no cache reset).
    subject = new_subject()
    with clock.frozen_at(clock.now()):
        for _ in range(2):
            assert (await client.get(ME, headers=token(ws.org, subject))).status_code == 401
        clock.advance(timedelta(seconds=59))
        assert (await client.get(ME, headers=token(ws.org, subject))).status_code == 401
        assert directory.lookups == [("user", subject)]
        seed(directory, ws.org, subject)  # Clerk now knows the user
        clock.advance(timedelta(seconds=2))
        r = await client.get(ME, headers=token(ws.org, subject))
        assert r.status_code == 200, r.text
    assert directory.lookups == [
        ("user", subject),
        ("user", subject),
        ("membership", ws.org, subject),
    ]


# ---------------------------------------------------------------- AC5


async def test_ac5_refused_org_never_calls_directory(
    client: httpx.AsyncClient, api_sessions: SessionMaker, directory: FakeOrganizationDirectory
) -> None:
    tag = uuid.uuid4().hex[:10]
    org_id, newcomer, known = f"org_{tag}", new_subject(), new_subject()
    refused = await ClerkSyncService(api_sessions, get_settings()).handle(
        "organization.created",
        {"id": org_id, "name": "Synthetic Havana Traders", "public_metadata": {"country": "CU"}},
    )
    assert refused is False  # screened out: never a tenant (ADR 0120)
    seed(directory, org_id, newcomer)
    seed(directory, org_id, known)
    await link_identity(api_sessions, known)

    for subject in (newcomer, known):
        r = await client.get(ME, headers=token(org_id, subject))
        assert r.status_code == 403, r.text
        assert r.json()["details"] == {"code": "workspace_refused"}
    assert directory.lookups == []
    assert await identities(api_sessions, newcomer) == []


# ---------------------------------------------------------------- AC6


@pytest.mark.parametrize("provider", ["fake", "oidc"])
async def test_ac6_fake_and_oidc_unchanged(
    client: httpx.AsyncClient,
    ws: Workspace,
    directory: FakeOrganizationDirectory,
    provider: str,
) -> None:
    newcomer, known = new_subject(), new_subject()
    seed(directory, ws.org, newcomer)
    seed(directory, ws.org, known)
    await link_identity(ws.sessions, known, provider=provider)

    r = await client.get(ME, headers=token(ws.org, newcomer, provider))
    assert r.status_code == 401
    assert r.json()["detail"] == NOT_SET_UP
    r = await client.get(ME, headers=token(ws.org, known, provider))
    assert r.status_code == 403
    assert r.json()["detail"] == NO_ACCESS
    assert directory.lookups == []
    assert await identities(ws.sessions, newcomer) == []
    # Existing members are untouched.
    assert (await client.get(ME, headers=ws.headers())).status_code == 200


async def test_ac6_without_a_clerk_secret_key_nothing_is_asked(
    client: httpx.AsyncClient,
    ws: Workspace,
    directory: FakeOrganizationDirectory,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    # The real gate: `AUTH_PROVIDER=clerk` but no `CLERK_SECRET_KEY` -> no directory at all.
    monkeypatch.setattr(auth_service, "jit_directory", REAL_JIT_DIRECTORY)
    monkeypatch.setattr(get_settings(), "clerk_secret_key", None)
    subject = new_subject()
    seed(directory, ws.org, subject)
    r = await client.get(ME, headers=token(ws.org, subject))
    assert r.status_code == 401
    assert r.json()["detail"] == NOT_SET_UP
    assert directory.lookups == []


# ---------------------------------------------------------------- AC7


async def test_ac7_membership_only_in_matching_tenant(
    client: httpx.AsyncClient,
    ws: Workspace,
    other_ws: Workspace,
    directory: FakeOrganizationDirectory,
) -> None:
    subject = new_subject()
    seed(directory, ws.org, subject)
    # A provider answer about another organization is never taken for the token's one.
    directory.memberships[(other_ws.org, subject)] = DirectoryMembership(
        org_external_id=ws.org, user_subject=subject, role="org:member"
    )
    r = await client.get(ME, headers=token(other_ws.org, subject))
    assert r.status_code == 403
    assert r.json()["detail"] == NO_ACCESS
    user_id = (await identities(ws.sessions, subject))[0].user_id
    assert await memberships(ws.sessions, other_ws.tenant_id, user_id) == []
    assert await memberships(ws.sessions, ws.tenant_id, user_id) == []

    # Its own organization's token joins its own workspace only.
    ok = await client.get(ME, headers=token(ws.org, subject))
    assert ok.status_code == 200, ok.text
    assert ok.json()["tenant"]["id"] == str(ws.tenant_id)
    assert len(await memberships(ws.sessions, ws.tenant_id, user_id)) == 1
    assert await memberships(ws.sessions, other_ws.tenant_id, user_id) == []
    # And the other workspace still refuses it.
    again = await client.get(ME, headers=token(other_ws.org, subject))
    assert again.status_code == 403
