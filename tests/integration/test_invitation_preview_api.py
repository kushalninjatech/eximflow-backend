"""`GET /api/v1/invitations/{id}/preview` (#61, ACC-03): the public accept-invitation page's data —
display fields only, the address masked, every miss one 404, 30 a minute per IP, the emailed link
carries the invitation id, and the read after the lookup is the looked-up tenant's only."""

from __future__ import annotations

import uuid
from datetime import datetime, timedelta
from typing import Any

import httpx
import pytest
from fastapi import FastAPI
from sqlalchemy import select, text, update

from app.api import ratelimits
from app.api.deps import base as deps_base  # #799: patch where the provider reads it
from app.clients.auth.fake import FakeOrganizationDirectory
from app.clients.ratelimit.fake import MemoryRateLimiter
from app.core import clock
from app.core.config import get_settings
from app.core.constants import ActorType
from app.core.tenancy import TenantContext
from app.db.session import tenant_session
from app.models.invitation import Invitation
from app.models.outbox import OutboxItem
from app.models.tenant import Tenant
from app.repositories.invitation_preview import InvitationPreviewRepository
from tests.integration.access.conftest import API, Directory, clerk_joins
from tests.integration.conftest import Workspace, WorkspaceFactory
from tests.openapi_spec import openapi_spec

pytestmark = pytest.mark.integration

INV = f"{API}/workspace/invitations"
FIELDS = {
    "workspace_name",
    "workspace_initial",
    "workspace_country",
    "role",
    "role_label",
    "invited_by",
    "email_masked",
    "status",
    "expires_at",
}


@pytest.fixture
def directory(ws: Workspace) -> Directory:
    return Directory(FakeOrganizationDirectory(), ws)


def preview_url(invitation_id: str) -> str:
    return f"{API}/invitations/{invitation_id}/preview"


def ctx(ws: Workspace) -> TenantContext:
    return TenantContext(tenant_id=ws.tenant_id, actor_type=ActorType.SYSTEM)


async def invite(
    client: httpx.AsyncClient, ws: Workspace, address: str, role: str = "operations"
) -> dict[str, Any]:
    r = await client.post(INV, json={"email": address, "role": role}, headers=ws.headers())
    assert r.status_code == 201, r.text
    data: dict[str, Any] = r.json()
    return data


async def tenant_name(ws: Workspace) -> str:
    async with tenant_session(ctx(ws), ws.sessions) as s:
        name = (await s.execute(select(Tenant.name).where(Tenant.id == ws.tenant_id))).scalar_one()
    return str(name)


async def invitation_row(ws: Workspace, invitation_id: str) -> dict[str, Any]:
    async with tenant_session(ctx(ws), ws.sessions) as s:
        inv = await s.get(Invitation, uuid.UUID(invitation_id))
        assert inv is not None
        return {
            "status": inv.status,
            "updated_at": inv.updated_at,
            "expires_at": inv.expires_at,
            "accepted_at": inv.accepted_at,
        }


async def audit_count(ws: Workspace, invitation_id: str) -> int:
    async with tenant_session(ctx(ws), ws.sessions) as s:
        count = (
            await s.execute(
                text("SELECT count(*) FROM audit_log WHERE subject_id = :id"),
                {"id": uuid.UUID(invitation_id)},
            )
        ).scalar_one()
    return int(count)


def problem_without_request(r: httpx.Response) -> dict[str, Any]:
    """The 404 body without what names the request itself (its path and trace id)."""
    body: dict[str, Any] = r.json()
    return {k: v for k, v in body.items() if k not in {"instance", "traceId"}}


# ---------------------------------------------------------------- AC1


async def test_ac1_pending_preview_masked(client: httpx.AsyncClient, ws: Workspace) -> None:
    tag = uuid.uuid4().hex[:6]
    address = f"nina.{tag}@harbourlane.example"
    inv = await invite(client, ws, address)

    # No Authorization header at all.
    r = await client.get(preview_url(inv["id"]))
    assert r.status_code == 200, r.text
    body = r.json()
    assert set(body) == FIELDS
    name = await tenant_name(ws)
    assert body["workspace_name"] == name
    assert body["workspace_initial"] == name[0].upper()
    assert body["workspace_country"] == "IN"
    assert (body["role"], body["role_label"]) == ("operations", "Operations")
    assert body["invited_by"] == "Synthetic"  # the owner, "Synthetic Owner"
    assert body["email_masked"] == "n***@h***.example"
    assert body["status"] == "pending"
    assert datetime.fromisoformat(body["expires_at"]) == datetime.fromisoformat(inv["expires_at"])
    # Nothing that identifies the tenant or the full address.
    raw = r.text
    for secret in (str(ws.tenant_id), ws.org, address, tag, "synthetic-", "harbourlane"):
        assert secret not in raw

    # Once the provider has it (outbox sent) it is still pending to the invitee.
    async with tenant_session(ctx(ws), ws.sessions) as s:
        await s.execute(
            update(OutboxItem)
            .where(OutboxItem.subject_id == uuid.UUID(inv["id"]))
            .values(status="sent")
        )
    assert (await client.get(preview_url(inv["id"]))).json()["status"] == "pending"


def test_openapi_contract(app: FastAPI) -> None:
    op = openapi_spec()["paths"][f"{API}/invitations/{{invitation_id}}/preview"]["get"]
    assert op["summary"] == "Preview an invitation"
    assert op["tags"] == ["workspace"]
    assert op["operationId"] == "preview_invitation"
    assert op["x-screens"] == ["ACC-03"]
    assert "security" not in op or op["security"] == []


# ---------------------------------------------------------------- AC2


async def test_ac2_closed_invitations_show_their_status(
    client: httpx.AsyncClient, ws: Workspace, directory: Directory
) -> None:
    # Expired.
    expired = await invite(client, ws, f"exp-{uuid.uuid4().hex[:6]}@example.test")
    async with tenant_session(ctx(ws), ws.sessions) as s:
        await s.execute(
            update(Invitation)
            .where(Invitation.id == uuid.UUID(expired["id"]))
            .values(expires_at=clock.now() - timedelta(minutes=1))
        )
    # Revoked.
    revoked = await invite(client, ws, f"rev-{uuid.uuid4().hex[:6]}@example.test")
    assert (await client.delete(f"{INV}/{revoked['id']}", headers=ws.headers())).status_code == 200
    # Accepted (the provider's webhook).
    accepted_address = f"acc-{uuid.uuid4().hex[:6]}@example.test"
    accepted = await invite(client, ws, accepted_address, role="sales")
    await directory.dispatch()
    await clerk_joins(ws, email=accepted_address)

    for inv, shown in ((expired, "expired"), (revoked, "revoked"), (accepted, "accepted")):
        before = await invitation_row(ws, inv["id"])
        audits = await audit_count(ws, inv["id"])
        r = await client.get(preview_url(inv["id"]))
        assert r.status_code == 200, r.text
        assert set(r.json()) == FIELDS
        assert r.json()["status"] == shown
        # A read: no other change.
        assert await invitation_row(ws, inv["id"]) == before
        assert await audit_count(ws, inv["id"]) == audits


# ---------------------------------------------------------------- AC3


async def test_ac3_unknown_malformed_or_deleted_is_one_404(
    client: httpx.AsyncClient, make_workspace: WorkspaceFactory
) -> None:
    gone = await make_workspace()
    inv = await invite(client, gone, f"gone-{uuid.uuid4().hex[:6]}@example.test")
    assert (await client.get(preview_url(inv["id"]))).status_code == 200
    async with tenant_session(ctx(gone), gone.sessions) as s:
        await s.execute(update(Tenant).where(Tenant.id == gone.tenant_id).values(status="deleted"))

    misses = [
        str(uuid.uuid4()),  # unknown
        "not-a-uuid",  # malformed
        "1" * 100,
        "00000000-0000-0000-0000-000000000000",
        inv["id"],  # a deleted workspace's
    ]
    bodies = []
    for miss in misses:
        r = await client.get(preview_url(miss))
        assert r.status_code == 404, (miss, r.text)
        assert r.headers["content-type"].startswith("application/problem+json")
        assert r.json()["details"] == {"code": "invitation_not_found"}
        bodies.append(problem_without_request(r))
    assert all(b == bodies[0] for b in bodies)


# ---------------------------------------------------------------- AC4


async def test_ac4_over_30_a_minute_from_one_ip_is_a_429(
    app: FastAPI, client: httpx.AsyncClient, ws: Workspace, monkeypatch: pytest.MonkeyPatch
) -> None:
    real = get_settings()
    monkeypatch.setattr(
        ratelimits, "get_settings", lambda: real.model_copy(update={"http_rate_limits": True})
    )
    limiter = MemoryRateLimiter()
    app.dependency_overrides[ratelimits.get_request_rate_limiter] = lambda: limiter
    inv = await invite(client, ws, f"rl-{uuid.uuid4().hex[:6]}@example.test")
    # Misses count too (they are what guessing looks like).
    for i in range(30):
        target = inv["id"] if i % 2 else str(uuid.uuid4())
        assert (await client.get(preview_url(target))).status_code in (200, 404)
    r = await client.get(preview_url(inv["id"]))
    assert r.status_code == 429, r.text
    assert int(r.headers["Retry-After"]) >= 1
    # Another address is not throttled.
    other = httpx.AsyncClient(
        transport=httpx.ASGITransport(app=app, client=("203.0.113.9", 5000)),
        base_url="http://test",
    )
    async with other:
        assert (await other.get(preview_url(inv["id"]))).status_code == 200


# ---------------------------------------------------------------- AC5


async def test_ac5_invitation_redirect_url_carries_the_id(
    client: httpx.AsyncClient, ws: Workspace, monkeypatch: pytest.MonkeyPatch
) -> None:
    base = "https://app.eximflow.example/invite"
    real = get_settings()
    monkeypatch.setattr(
        deps_base,
        "get_settings",
        lambda: real.model_copy(update={"invitation_redirect_url": base}),
    )
    inv = await invite(client, ws, f"link-{uuid.uuid4().hex[:6]}@example.test")
    async with tenant_session(ctx(ws), ws.sessions) as s:
        item = (
            await s.execute(
                select(OutboxItem).where(
                    OutboxItem.subject_id == uuid.UUID(inv["id"]),
                    OutboxItem.kind == "auth.invitation.create",
                )
            )
        ).scalar_one()
    assert item.payload["redirect_url"] == f"{base}/{inv['id']}"
    assert item.payload["invitation_id"] == inv["id"]


# ---------------------------------------------------------------- AC7


async def test_ac7_rls_after_lookup(
    client: httpx.AsyncClient, make_workspace: WorkspaceFactory
) -> None:
    a = await make_workspace(country="HK", currency="HKD")
    b = await make_workspace(country="DE", currency="EUR")
    # The same address invited by both workspaces, with different roles.
    address = f"same-{uuid.uuid4().hex[:6]}@collide.example"
    inv_a = await invite(client, a, address, role="finance")
    inv_b = await invite(client, b, address, role="viewer")

    pa = (await client.get(preview_url(inv_a["id"]))).json()
    pb = (await client.get(preview_url(inv_b["id"]))).json()
    assert (pa["workspace_name"], pa["workspace_country"], pa["role"]) == (
        await tenant_name(a),
        "HK",
        "finance",
    )
    assert (pb["workspace_name"], pb["workspace_country"], pb["role"]) == (
        await tenant_name(b),
        "DE",
        "viewer",
    )

    # The read runs under RLS: tenant A's transaction cannot see B's invitation, and the lookup
    # function returns only a tenant id.
    async with tenant_session(ctx(a), a.sessions) as s:
        repo = InvitationPreviewRepository(s)
        assert await repo.load(uuid.UUID(inv_b["id"])) is None
        own = await repo.load(uuid.UUID(inv_a["id"]))
        assert own is not None
        assert own.tenant.id == a.tenant_id
        assert await repo.tenant_for(uuid.UUID(inv_b["id"])) == b.tenant_id
        row = (
            await s.execute(text("SELECT invitation_tenant(:id)"), {"id": uuid.UUID(inv_b["id"])})
        ).one()
        assert tuple(row) == (b.tenant_id,)
        # Read directly, B's invitation is invisible in A's transaction.
        visible = (
            await s.execute(select(Invitation.id).where(Invitation.id == uuid.UUID(inv_b["id"])))
        ).all()
        assert visible == []
