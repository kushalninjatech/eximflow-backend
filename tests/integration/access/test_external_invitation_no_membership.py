"""An accepted application-level (external) invitation never creates a membership (ADR 0450).

End to end through the real outbox dispatcher, the Clerk webhook and the auth dependency with
just-in-time provisioning (ADR 0262). The token verifier is a stub that reports the provider and
organization named in the token (`clerk:<org>:<subject>`, or `clerk::<subject>` for a session
with no organization), standing in for a verified Clerk token; the directory is the fake, seeded
with what Clerk's Backend API would answer after the outside person signed up.
"""

from __future__ import annotations

import base64
import json
import time
import uuid
from collections.abc import Iterator
from typing import Any

import httpx
import pytest
from fastapi import FastAPI
from pydantic import SecretStr
from sqlalchemy import func, select

from app.api.deps import get_auth
from app.clients.auth.base import DirectoryUser, Principal
from app.clients.auth.clerk import external_metadata
from app.clients.auth.fake import FakeAuthProvider, FakeOrganizationDirectory
from app.clients.auth.sender import OrganizationActionSender
from app.clients.messaging.fake import FakeMessagingSender
from app.clients.ratelimit.fake import MemoryRateLimiter
from app.core import clock
from app.core.access_constants import AuthOutboxKind
from app.core.config import get_settings
from app.core.constants import ActorType
from app.core.exceptions import UnauthorizedError
from app.core.tenancy import TenantContext
from app.core.webhook_signing import sign, svix_key
from app.db.session import system_session, tenant_session
from app.models.audit import AuditLog
from app.models.membership import Membership
from app.models.outbox import OutboxItem
from app.models.user import AuthIdentity, User
from app.repositories.reliability import OutboxRepository
from app.services import auth_service
from app.services.outbox_dispatcher import OutboxDispatcher
from tests.integration.conftest import Workspace

ME = "/api/v1/me"
MEMBERS = "/api/v1/workspace/members"
CLERK_URL = "/api/v1/webhooks/clerk"
WEBHOOK_SECRET = "whsec_" + base64.b64encode(b"clerk-external-invite-secret-0123").decode()
CHOOSE_WORKSPACE = "Choose a workspace to continue."
NO_ACCESS = "You don't have access to this workspace."


class StubVerifier:
    """A verified token's principal: `<provider>:<org>:<subject>`; an empty org is a session
    with no organization (what an external invitee has), or a `fake:` token."""

    async def verify(self, bearer_token: str) -> Principal:
        provider, _, rest = bearer_token.partition(":")
        if provider == "fake":
            return await FakeAuthProvider().verify(bearer_token)
        org, _, subject = rest.partition(":")
        if provider != "clerk" or not subject:
            raise UnauthorizedError("invalid token")
        return Principal(provider=provider, subject=subject, org_external_id=org or None)


@pytest.fixture
def clerk_directory(
    app: FastAPI, monkeypatch: pytest.MonkeyPatch
) -> Iterator[FakeOrganizationDirectory]:
    """The configured Clerk directory (JIT on), verified Clerk tokens and webhooks signed for
    Clerk (`AUTH_PROVIDER=clerk`), as `tests/integration/test_auth_jit.py` sets them up."""
    fake = FakeOrganizationDirectory()
    settings = get_settings()
    monkeypatch.setattr(settings, "auth_provider", "clerk")
    monkeypatch.setattr(settings, "auth_webhook_secret", SecretStr(WEBHOOK_SECRET))
    monkeypatch.setattr(auth_service, "jit_directory", lambda settings=None: fake)
    app.dependency_overrides[get_auth] = StubVerifier
    auth_service.negative_cache.clear()
    yield fake
    auth_service.negative_cache.clear()


def token(org: str, subject: str) -> dict[str, str]:
    return {"Authorization": f"Bearer clerk:{org}:{subject}"}


def webhook(event_type: str, data: dict[str, Any]) -> tuple[bytes, dict[str, str]]:
    body = json.dumps({"type": event_type, "object": "event", "data": data}).encode()
    ts, mid = str(int(time.time())), f"msg_{uuid.uuid4().hex[:12]}"
    sig = sign(svix_key(WEBHOOK_SECRET), mid, ts, body)
    return body, {"svix-id": mid, "svix-timestamp": ts, "svix-signature": f"v1,{sig}"}


def system_ctx(ws: Workspace) -> TenantContext:
    return TenantContext(tenant_id=ws.tenant_id, actor_type=ActorType.SYSTEM)


async def dispatch(ws: Workspace, fake: FakeOrganizationDirectory) -> dict[uuid.UUID, str]:
    sender = OrganizationActionSender(fake)
    dispatcher = OutboxDispatcher.on_sessions(
        ws.sessions,
        FakeMessagingSender(),
        MemoryRateLimiter(),
        actions={kind: sender for kind in sender.kinds},
    )
    return (await dispatcher.dispatch_tenant(ws.tenant_id)).outcomes


async def memberships_of(ws: Workspace, user_id: uuid.UUID) -> list[Membership]:
    async with tenant_session(system_ctx(ws), ws.sessions) as s:
        stmt = select(Membership).where(Membership.user_id == user_id)
        return list((await s.execute(stmt)).scalars())


async def membership_audit_count(ws: Workspace) -> int:
    async with tenant_session(system_ctx(ws), ws.sessions) as s:
        stmt = (
            select(func.count()).select_from(AuditLog).where(AuditLog.subject_type == "membership")
        )
        return int((await s.execute(stmt)).scalar_one())


async def identity_of(ws: Workspace, subject: str) -> AuthIdentity | None:
    async with system_session(ws.sessions) as s:
        stmt = select(AuthIdentity).where(AuthIdentity.subject == subject)
        return (await s.execute(stmt)).scalar_one_or_none()


async def test_ac7_external_invitee_never_becomes_a_member(
    client: httpx.AsyncClient, ws: Workspace, clerk_directory: FakeOrganizationDirectory
) -> None:
    fake = clerk_directory
    subject = f"user_{uuid.uuid4().hex[:12]}"
    email = f"broker-{uuid.uuid4().hex[:8]}@harbourline-cha.example"
    external_user_id = str(uuid.uuid4())
    key = f"external-user:{external_user_id}:invite:1"
    audits_before = await membership_audit_count(ws)

    # (a) #173 enqueues the invitation; the real dispatcher carries it out.
    async with tenant_session(system_ctx(ws), ws.sessions) as s:
        item = await OutboxRepository(s).enqueue(
            tenant_id=ws.tenant_id,
            kind=AuthOutboxKind.EXTERNAL_INVITE.value,
            payload={
                "email": email,
                "external_user_id": external_user_id,
                "redirect_url": "https://app.example.test/portal/accept",
                "expires_in_days": 14,
                "summary": f"Invite {email} (customs broker)",
            },
            idempotency_key=key,
            now=clock.now(),
        )
        item_id = item.id
    assert await dispatch(ws, fake) == {item_id: "sent"}
    async with tenant_session(system_ctx(ws), ws.sessions) as s:
        sent = (await s.execute(select(OutboxItem).where(OutboxItem.id == item_id))).scalar_one()
        assert sent.status == "sent"
        invitation_id = sent.provider_message_id
    assert invitation_id is not None
    assert list(fake.user_invitations) == [invitation_id]
    invited = fake.user_invitations[invitation_id]
    assert (invited.email, invited.tenant_id, invited.invitation_key) == (
        email,
        str(ws.tenant_id),
        key,
    )
    assert fake.invitations == {}  # no organization invitation
    assert (fake.memberships, fake.revoked, fake.removed) == ({}, [], [])

    # (b) The person accepts and signs up: Clerk knows the user, with no membership, and sends
    # `user.created` carrying the invitation's metadata (copied to the user's public metadata).
    fake.users[subject] = DirectoryUser(subject=subject, email=email, first_name="Ravi")
    body, headers = webhook(
        "user.created",
        {
            "id": subject,
            "email_addresses": [{"id": "idn_1", "email_address": email}],
            "primary_email_address_id": "idn_1",
            "first_name": "Ravi",
            "last_name": "Menon",
            "public_metadata": external_metadata(invited),
        },
    )
    delivered = await client.post(CLERK_URL, content=body, headers=headers)
    assert delivered.status_code == 200, delivered.text
    assert delivered.json() == {"status": "processed"}
    identity = await identity_of(ws, subject)
    assert identity is not None
    assert identity.provider == "clerk"
    async with system_session(ws.sessions) as s:
        user = (await s.execute(select(User).where(User.id == identity.user_id))).scalar_one()
    assert user.email == email
    assert await memberships_of(ws, identity.user_id) == []

    # (c) A session with no organization (what the invitee has) is refused before any lookup.
    no_org = await client.get(ME, headers={"Authorization": f"Bearer clerk::{subject}"})
    assert no_org.status_code == 403, no_org.text
    assert no_org.json()["detail"] == CHOOSE_WORKSPACE
    assert fake.lookups == []

    # (d) Naming the inviting workspace's organization: JIT asks Clerk, which has no membership.
    me = await client.get(ME, headers=token(ws.org, subject))
    assert me.status_code == 403, me.text
    assert me.json()["detail"] == NO_ACCESS
    assert fake.lookups == [("membership", ws.org, subject)]
    members = await client.get(MEMBERS, headers=token(ws.org, subject))
    assert members.status_code == 403, members.text
    assert members.json()["detail"] == NO_ACCESS

    # (e) Still no membership, and no membership was ever audited.
    assert await memberships_of(ws, identity.user_id) == []
    assert await membership_audit_count(ws) == audits_before


async def test_ac7_revoke_runs_through_the_dispatcher_off_the_org_path(
    ws: Workspace, clerk_directory: FakeOrganizationDirectory
) -> None:
    """The revoke kind runs through the real dispatcher too, and stays off the org path."""
    fake = clerk_directory
    email = f"forwarder-{uuid.uuid4().hex[:8]}@example.test"
    external_user_id = str(uuid.uuid4())
    async with tenant_session(system_ctx(ws), ws.sessions) as s:
        item = await OutboxRepository(s).enqueue(
            tenant_id=ws.tenant_id,
            kind=AuthOutboxKind.EXTERNAL_INVITE.value,
            payload={"email": email, "external_user_id": external_user_id, "summary": "x"},
            idempotency_key=f"external-user:{external_user_id}:invite:1",
            now=clock.now(),
        )
        invite_id = item.id
    assert await dispatch(ws, fake) == {invite_id: "sent"}
    (invitation_id,) = fake.user_invitations

    async with tenant_session(system_ctx(ws), ws.sessions) as s:
        item = await OutboxRepository(s).enqueue(
            tenant_id=ws.tenant_id,
            kind=AuthOutboxKind.EXTERNAL_REVOKE.value,
            payload={"external_id": invitation_id, "summary": "Withdraw"},
            idempotency_key=f"external-user:{external_user_id}:revoke:1",
            now=clock.now(),
        )
        revoke_id = item.id
    assert await dispatch(ws, fake) == {revoke_id: "sent"}
    async with tenant_session(system_ctx(ws), ws.sessions) as s:
        done = (await s.execute(select(OutboxItem).where(OutboxItem.id == revoke_id))).scalar_one()
        assert done.provider_message_id == invitation_id
    assert fake.revoked_user_invitations == [invitation_id]
    assert (fake.invitations, fake.revoked, fake.removed) == ({}, [], [])
