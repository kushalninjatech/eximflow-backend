"""`POST /api/v1/workspaces` end to end (ADR 0457): screened, claimed, created in the sign-in
provider, activated, idempotent, converging with Clerk's webhooks.

The token verifier is a stub standing in for a verified Clerk token: `clerk::<subject>` (no
active organization) or `clerk:<org>:<subject>`; the directory is the fake, seeded with what
Clerk's Backend API would answer.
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
from sqlalchemy import func, select, update

from app.api.deps import get_auth, get_workspace_directory
from app.clients.auth.base import DirectoryError, DirectoryUser, Principal
from app.clients.auth.fake import FakeAuthProvider, FakeOrganizationDirectory
from app.core import clock
from app.core.config import get_settings
from app.core.constants import ActorType
from app.core.exceptions import UnauthorizedError
from app.core.tenancy import TenantContext
from app.core.webhook_signing import sign, svix_key
from app.db.session import SessionMaker, system_session, tenant_session
from app.models.audit import AuditLog, DomainEvent
from app.models.entity import LegalEntity
from app.models.membership import Membership
from app.models.numbering import NumberingSeries
from app.models.screening import SignupScreening
from app.models.tenant import Tenant
from app.models.user import AuthIdentity, User
from app.packs.registry import get_pack
from app.schemas.workspace_create import WorkspaceCreate
from app.services import auth_service
from app.services.clerk_sync_service import ensure_user
from app.services.idempotency_service import request_hash
from tests.integration.conftest import Workspace

URL = "/api/v1/workspaces"
CLERK_URL = "/api/v1/webhooks/clerk"
WEBHOOK_SECRET = "whsec_" + base64.b64encode(b"clerk-create-workspace-secret-01").decode()


class StubVerifier:
    """A verified token's principal: `clerk:<org>:<subject>` (org may be empty), or `fake:`."""

    async def verify(self, bearer_token: str) -> Principal:
        provider, _, rest = bearer_token.partition(":")
        if provider == "fake":
            return await FakeAuthProvider().verify(bearer_token)
        org, _, subject = rest.partition(":")
        if provider != "clerk" or not subject:
            raise UnauthorizedError("invalid token")
        return Principal(provider=provider, subject=subject, org_external_id=org or None)


@pytest.fixture
def directory(app: FastAPI, monkeypatch: pytest.MonkeyPatch) -> Iterator[FakeOrganizationDirectory]:
    fake = FakeOrganizationDirectory()
    settings = get_settings()
    monkeypatch.setattr(settings, "auth_provider", "clerk")
    monkeypatch.setattr(settings, "auth_webhook_secret", SecretStr(WEBHOOK_SECRET))
    monkeypatch.setattr(auth_service, "jit_directory", lambda settings=None: fake)
    app.dependency_overrides[get_auth] = StubVerifier
    app.dependency_overrides[get_workspace_directory] = lambda: fake
    auth_service.negative_cache.clear()
    yield fake
    auth_service.negative_cache.clear()


def person(directory: FakeOrganizationDirectory) -> str:
    subject = f"user_{uuid.uuid4().hex[:12]}"
    directory.users[subject] = DirectoryUser(
        subject=subject, email=f"{subject}@example.test", first_name="Asha", last_name="Rao"
    )
    return subject


def auth(subject: str, org: str = "") -> dict[str, str]:
    return {"Authorization": f"Bearer clerk:{org}:{subject}"}


def headers(subject: str, key: str | None = None, org: str = "") -> dict[str, str]:
    out = auth(subject, org)
    out["Idempotency-Key"] = key or str(uuid.uuid4())
    return out


def body(**kw: Any) -> dict[str, Any]:
    base: dict[str, Any] = {
        "name": f"Harbour Lane Trading {uuid.uuid4().hex[:6]}",
        "country": "hk",
        "base_currency": "hkd",
        "trade_roles": ["trader", "importer"],
    }
    return {**base, **kw}


def webhook(event_type: str, data: dict[str, Any]) -> tuple[bytes, dict[str, str]]:
    raw = json.dumps({"type": event_type, "object": "event", "data": data}).encode()
    ts, mid = str(int(time.time())), f"msg_{uuid.uuid4().hex[:12]}"
    sig = sign(svix_key(WEBHOOK_SECRET), mid, ts, raw)
    return raw, {"svix-id": mid, "svix-timestamp": ts, "svix-signature": f"v1,{sig}"}


def org_json(org_id: str, created: dict[str, object]) -> dict[str, Any]:
    """Clerk's `Organization` for an organization the fake created."""
    return {
        "id": org_id,
        "object": "organization",
        "name": created["name"],
        "slug": None,
        "created_by": created["created_by"],
        "public_metadata": created["public_metadata"],
    }


async def user_id_of(sessions: SessionMaker, subject: str) -> uuid.UUID | None:
    async with system_session(sessions) as s:
        found = await s.execute(select(AuthIdentity.user_id).where(AuthIdentity.subject == subject))
        return found.scalar_one_or_none()


async def known(sessions: SessionMaker, subject: str) -> uuid.UUID:
    """The `user.created` webhook already arrived: the directory isn't asked for this person."""
    return await ensure_user(
        sessions,
        provider="clerk",
        subject=subject,
        email=f"{subject}@example.test",
        name="Asha Rao",
        update=False,
    )


async def tenants_of(sessions: SessionMaker, subject: str) -> list[Tenant]:
    user_id = await user_id_of(sessions, subject)
    if user_id is None:
        return []
    async with system_session(sessions) as s:
        stmt = select(Tenant).where(Tenant.created_by_user_id == user_id)
        return list((await s.execute(stmt)).scalars())


async def tenants_named(sessions: SessionMaker, name: str) -> list[Tenant]:
    async with system_session(sessions) as s:
        return list((await s.execute(select(Tenant).where(Tenant.name == name))).scalars())


async def in_tenant[T](sessions: SessionMaker, tenant_id: uuid.UUID, model: type[T]) -> list[T]:
    ctx = TenantContext(tenant_id=tenant_id, actor_type=ActorType.SYSTEM)
    async with tenant_session(ctx, sessions) as s:
        return list((await s.execute(select(model))).scalars())


async def events(sessions: SessionMaker, tenant_id: uuid.UUID) -> list[DomainEvent]:
    rows = await in_tenant(sessions, tenant_id, DomainEvent)
    return [e for e in rows if e.type == "workspace.created"]


def code(r: httpx.Response) -> str | None:
    details = r.json().get("details") or {}
    value = details.get("code")
    return value if isinstance(value, str) else None


# ---------------------------------------------------------------- AC1


async def test_ac1_creates_org_and_active_tenant(
    client: httpx.AsyncClient, ws: Workspace, directory: FakeOrganizationDirectory
) -> None:
    subject = person(directory)
    payload = body()
    r = await client.post(URL, json=payload, headers=headers(subject))
    assert r.status_code == 201, r.text
    out = r.json()
    assert out["screening"] == "clear"
    assert (out["country"], out["base_currency"]) == ("HK", "HKD")
    assert out["trade_roles"] == ["trader", "importer"]
    assert out["fiscal_year_start_month"] == get_pack("HK").fiscal_year_start_month
    assert out["data_region"] == get_settings().region
    assert out["name"] == payload["name"]

    (org_id,) = directory.organizations
    assert out["external_org_id"] == org_id
    sent = directory.organizations[org_id]
    assert sent["name"] == payload["name"]
    assert sent["created_by"] == subject
    assert sent["public_metadata"] == {
        "country": "HK",
        "base_currency": "HKD",
        "trade_roles": ["trader", "importer"],
        "eximflow_tenant_id": out["tenant_id"],
    }

    (tenant,) = await tenants_of(ws.sessions, subject)
    assert str(tenant.id) == out["tenant_id"]
    assert (tenant.status, tenant.external_org_id) == ("active", org_id)
    assert (tenant.country, tenant.base_currency) == ("HK", "HKD")
    assert tenant.trade_roles == ["trader", "importer"]
    assert tenant.fiscal_year_start_month == get_pack("HK").fiscal_year_start_month
    assert tenant.slug == out["slug"]
    assert tenant.home_cell == get_settings().cell_id

    user_id = await user_id_of(ws.sessions, subject)
    (membership,) = await in_tenant(ws.sessions, tenant.id, Membership)
    assert (membership.user_id, membership.role, membership.status) == (user_id, "owner", "active")
    assert await in_tenant(ws.sessions, tenant.id, NumberingSeries)
    assert await in_tenant(ws.sessions, tenant.id, LegalEntity)
    audits = [
        a
        for a in await in_tenant(ws.sessions, tenant.id, AuditLog)
        if (a.action, a.subject_type) == ("create", "tenant")
    ]
    assert len(audits) == 1
    assert audits[0].summary == f"Workspace {payload['name']} created"
    (event,) = await events(ws.sessions, tenant.id)
    assert event.actor_id == user_id

    # Edge cases: a second workspace from a session with an active organization, in a country
    # without its own pack (the global fiscal year), and a name that slugifies to a taken slug.
    second = body(name=payload["name"], country="pa", base_currency="usd", trade_roles=["exporter"])
    r2 = await client.post(URL, json=second, headers=headers(subject, org=org_id))
    assert r2.status_code == 201, r2.text
    assert r2.json()["fiscal_year_start_month"] == get_pack("PA").fiscal_year_start_month
    assert r2.json()["slug"] != out["slug"]
    assert r2.json()["slug"].startswith(out["slug"][:50])
    assert len(await tenants_of(ws.sessions, subject)) == 2


# ---------------------------------------------------------------- AC2


async def test_ac2_idempotent_replay_and_key_errors(
    client: httpx.AsyncClient, ws: Workspace, directory: FakeOrganizationDirectory
) -> None:
    subject = person(directory)
    key = str(uuid.uuid4())
    payload = body()
    first = await client.post(URL, json=payload, headers=headers(subject, key))
    assert first.status_code == 201, first.text
    again = await client.post(URL, json=payload, headers=headers(subject, key))
    assert again.status_code == 201, again.text
    assert again.json() == first.json()
    assert len(directory.organizations) == 1
    assert len(await tenants_of(ws.sessions, subject)) == 1

    other = await client.post(
        URL, json=body(name="Another Name Ltd"), headers=headers(subject, key)
    )
    assert other.status_code == 409, other.text
    assert code(other) == "idempotency_key_reused"

    missing = await client.post(URL, json=body(), headers=auth(subject))
    assert missing.status_code == 428, missing.text
    assert code(missing) == "idempotency_key_required"

    too_long = await client.post(URL, json=body(), headers=headers(subject, "k" * 201))
    assert too_long.status_code == 422
    assert len(directory.organizations) == 1
    assert len(await tenants_of(ws.sessions, subject)) == 1


# ---------------------------------------------------------------- AC3


async def test_ac3_refused_country_creates_nothing(
    client: httpx.AsyncClient, ws: Workspace, directory: FakeOrganizationDirectory
) -> None:
    subject = person(directory)
    payload = body(country="IR", base_currency="IRR")
    key = str(uuid.uuid4())
    for _ in range(2):  # a retry with the same key is refused again
        r = await client.post(URL, json=payload, headers=headers(subject, key))
        assert r.status_code == 403, r.text
        assert code(r) == "jurisdiction_restricted"
        assert r.json()["details"]["jurisdiction"] == "IR"
    assert directory.organizations == {}
    assert await tenants_named(ws.sessions, payload["name"]) == []
    assert await tenants_of(ws.sessions, subject) == []
    async with system_session(ws.sessions) as s:
        stmt = select(SignupScreening).where(SignupScreening.workspace_name == payload["name"])
        rows = list((await s.execute(stmt)).scalars())
    assert [(r.decision, r.source, r.jurisdiction) for r in rows] == [
        ("refused", "signup", "IR"),
        ("refused", "signup", "IR"),
    ]


# ---------------------------------------------------------------- AC4


async def test_ac4_review_country_is_created_and_flagged(
    client: httpx.AsyncClient, ws: Workspace, directory: FakeOrganizationDirectory
) -> None:
    subject = person(directory)
    key = str(uuid.uuid4())
    payload = body(country="BY", base_currency="BYN")
    r = await client.post(URL, json=payload, headers=headers(subject, key))
    assert r.status_code == 201, r.text
    assert r.json()["screening"] == "review"
    (tenant,) = await tenants_of(ws.sessions, subject)
    assert (tenant.status, tenant.screening_status, tenant.screening_jurisdiction) == (
        "active",
        "review",
        "BY",
    )
    assert len(directory.organizations) == 1
    replay = await client.post(URL, json=payload, headers=headers(subject, key))
    assert replay.json() == r.json()


async def test_ac4_resumed_claim_in_a_review_country_is_flagged(
    client: httpx.AsyncClient, ws: Workspace, directory: FakeOrganizationDirectory
) -> None:
    """A crash after the claim and before the flag: the resume flags it before activating."""
    subject = person(directory)
    user_id = await known(ws.sessions, subject)
    key, payload = str(uuid.uuid4()), body(country="BY", base_currency="BYN")
    digest = request_hash("POST", URL, WorkspaceCreate.model_validate(payload))
    tag = uuid.uuid4().hex[:10]
    async with system_session(ws.sessions) as s:
        s.add(
            Tenant(
                name=payload["name"],
                slug=f"crashed-{tag}",
                status="suspended",
                home_cell="it-1",
                country="BY",
                base_currency="BYN",
                trade_roles=["trader", "importer"],
                fiscal_year_start_month=get_pack("BY").fiscal_year_start_month,
                created_by_user_id=user_id,
                creation_key=key,
                creation_request_hash=digest,
                created_at=clock.now() - timedelta(minutes=5),
            )
        )
    r = await client.post(URL, json=payload, headers=headers(subject, key))
    assert r.status_code == 201, r.text
    assert r.json()["screening"] == "review"
    (tenant,) = await tenants_of(ws.sessions, subject)
    assert (tenant.status, tenant.screening_status, tenant.screening_jurisdiction) == (
        "active",
        "review",
        "BY",
    )
    (membership,) = await in_tenant(ws.sessions, tenant.id, Membership)
    assert membership.role == "owner"


# ---------------------------------------------------------------- AC5


async def test_ac5_webhooks_after_and_during_creation_converge(
    client: httpx.AsyncClient, ws: Workspace, directory: FakeOrganizationDirectory
) -> None:
    # After the 201: organization.created and the creator's membership change nothing.
    subject = person(directory)
    r = await client.post(URL, json=body(), headers=headers(subject))
    assert r.status_code == 201, r.text
    org_id = r.json()["external_org_id"]
    created = directory.organizations[org_id]
    raw, sig = webhook("organization.created", org_json(org_id, created))
    assert (await client.post(CLERK_URL, content=raw, headers=sig)).status_code == 200
    raw, sig = webhook(
        "organizationMembership.created",
        {
            "id": f"orgmem_{uuid.uuid4().hex[:8]}",
            "role": "org:admin",
            "organization": org_json(org_id, created),
            "public_user_data": {
                "user_id": subject,
                "identifier": f"{subject}@example.test",
                "first_name": "Asha",
                "last_name": "Rao",
            },
        },
    )
    assert (await client.post(CLERK_URL, content=raw, headers=sig)).status_code == 200
    (tenant,) = await tenants_of(ws.sessions, subject)
    (membership,) = await in_tenant(ws.sessions, tenant.id, Membership)
    assert membership.role == "owner"
    assert len(await events(ws.sessions, tenant.id)) == 1

    # During the provider call: the webhook adopts the claim; the request still answers 201.
    subject = person(directory)
    statuses: list[int] = []

    async def deliver(new_org: str, created: dict[str, object]) -> None:
        raw, sig = webhook("organization.created", org_json(new_org, created))
        delivered = await client.post(CLERK_URL, content=raw, headers=sig)
        statuses.append(delivered.status_code)
        adopted = await tenants_of(ws.sessions, subject)
        assert [(t.status, t.external_org_id) for t in adopted] == [("active", new_org)]

    directory.on_create_organization = deliver
    r = await client.post(URL, json=body(), headers=headers(subject))
    assert r.status_code == 201, r.text
    assert statuses == [200]
    (tenant,) = await tenants_of(ws.sessions, subject)
    assert str(tenant.id) == r.json()["tenant_id"]
    assert tenant.external_org_id == r.json()["external_org_id"]
    assert len(await events(ws.sessions, tenant.id)) == 1
    async with system_session(ws.sessions) as s:
        stmt = select(func.count()).select_from(Tenant).where(Tenant.name == tenant.name)
        assert (await s.execute(stmt)).scalar_one() == 1

    # Only claims made by `POST /workspaces` are adopted: metadata naming any other tenant
    # provisions nothing and changes nothing.
    stray = f"org_stray_{uuid.uuid4().hex[:10]}"
    raw, sig = webhook(
        "organization.created",
        {
            "id": stray,
            "name": "Stray Org",
            "created_by": subject,
            "public_metadata": {"eximflow_tenant_id": str(ws.tenant_id)},
        },
    )
    assert (await client.post(CLERK_URL, content=raw, headers=sig)).status_code == 200
    async with system_session(ws.sessions) as s:
        mine = await s.get(Tenant, ws.tenant_id)
        assert mine is not None
        assert mine.external_org_id == ws.org
        found = await s.execute(select(Tenant).where(Tenant.external_org_id == stray))
        assert found.scalar_one_or_none() is None


# ---------------------------------------------------------------- AC6


async def test_ac6_region_limit_and_provider_failure(
    app: FastAPI,
    client: httpx.AsyncClient,
    ws: Workspace,
    directory: FakeOrganizationDirectory,
) -> None:
    subject = person(directory)
    region = get_settings().region

    wrong = await client.post(URL, json=body(data_region="mars-1"), headers=headers(subject))
    assert wrong.status_code == 409, wrong.text
    assert code(wrong) == "region_unavailable"
    same = await client.post(URL, json=body(data_region=region), headers=headers(subject))
    assert same.status_code == 201, same.text

    # The provider is down: 503, nothing reachable; an immediate retry waits for the first
    # attempt; once it is over, the same key finishes the claim with one organization.
    subject = person(directory)
    await known(ws.sessions, subject)
    key = str(uuid.uuid4())
    payload = body()
    with clock.frozen_at(clock.now()):
        directory.fail_next = DirectoryError("clerk 503", retryable=True)
        down = await client.post(URL, json=payload, headers=headers(subject, key))
        assert down.status_code == 503, down.text
        assert code(down) == "auth_provider_unavailable"
        (claim,) = await tenants_of(ws.sessions, subject)
        assert (claim.status, claim.external_org_id) == ("suspended", None)
        busy = await client.post(URL, json=payload, headers=headers(subject, key))
        assert busy.status_code == 409, busy.text
        assert code(busy) == "workspace_creation_in_progress"
        clock.advance(timedelta(seconds=61))
        before = len(directory.organizations)
        done = await client.post(URL, json=payload, headers=headers(subject, key))
    assert done.status_code == 201, done.text
    assert len(directory.organizations) == before + 1
    (tenant,) = await tenants_of(ws.sessions, subject)
    assert (tenant.status, tenant.external_org_id) == ("active", done.json()["external_org_id"])
    assert len(await in_tenant(ws.sessions, tenant.id, Membership)) == 1
    assert len(await events(ws.sessions, tenant.id)) == 1

    # The provider refuses: 422, still nothing reachable.
    subject = person(directory)
    await known(ws.sessions, subject)
    directory.fail_next = DirectoryError("clerk refused: form_param_invalid", retryable=False)
    refused = await client.post(URL, json=body(), headers=headers(subject))
    assert refused.status_code == 422, refused.text
    assert code(refused) == "auth_provider_refused"
    assert [(t.status, t.external_org_id) for t in await tenants_of(ws.sessions, subject)] == [
        ("suspended", None)
    ]

    # No directory configured: 503.
    subject = person(directory)
    await known(ws.sessions, subject)
    app.dependency_overrides[get_workspace_directory] = lambda: None
    none = await client.post(URL, json=body(), headers=headers(subject))
    app.dependency_overrides[get_workspace_directory] = lambda: directory
    assert none.status_code == 503, none.text
    assert code(none) == "auth_provider_unavailable"

    # Five workspaces in the last 24 hours: the sixth is refused before anything is created.
    subject = person(directory)
    user_id = await known(ws.sessions, subject)
    async with system_session(ws.sessions) as s:
        for i in range(5):
            tag = uuid.uuid4().hex[:10]
            s.add(
                Tenant(
                    name=f"Earlier {tag}",
                    slug=f"earlier-{tag}",
                    home_cell="it-1",
                    country="HK",
                    base_currency="HKD",
                    external_org_id=f"org_earlier_{tag}",
                    created_by_user_id=user_id,
                    creation_key=f"key-{i}",
                    creation_request_hash="0" * 64,
                )
            )
    before = len(directory.organizations)
    limited = await client.post(URL, json=body(), headers=headers(subject))
    assert limited.status_code == 409, limited.text
    assert code(limited) == "workspace_limit"
    assert len(directory.organizations) == before
    # Older than 24 hours no longer counts.
    async with system_session(ws.sessions) as s:
        await s.execute(
            update(Tenant)
            .where(Tenant.created_by_user_id == user_id)
            .values(created_at=clock.now() - timedelta(hours=25))
        )
    allowed = await client.post(URL, json=body(), headers=headers(subject))
    assert allowed.status_code == 201, allowed.text

    # Claims whose provider call failed don't count once they are over.
    subject = person(directory)
    await known(ws.sessions, subject)
    for _ in range(5):
        directory.fail_next = DirectoryError("clerk 503", retryable=True)
        failed = await client.post(URL, json=body(), headers=headers(subject))
        assert failed.status_code == 503, failed.text
    async with system_session(ws.sessions) as s:
        user_id = await user_id_of(ws.sessions, subject)
        await s.execute(
            update(Tenant)
            .where(Tenant.created_by_user_id == user_id)
            .values(created_at=clock.now() - timedelta(minutes=5))
        )
    after_failures = await client.post(URL, json=body(), headers=headers(subject))
    assert after_failures.status_code == 201, after_failures.text


async def test_ac6_parallel_requests_respect_the_daily_limit(
    client: httpx.AsyncClient, ws: Workspace, directory: FakeOrganizationDirectory
) -> None:
    subject = person(directory)
    await known(ws.sessions, subject)
    answers = await asyncio.gather(
        *(client.post(URL, json=body(), headers=headers(subject)) for _ in range(6))
    )
    statuses = sorted(r.status_code for r in answers)
    assert statuses == [201, 201, 201, 201, 201, 409], [r.text for r in answers]
    (limited,) = [r for r in answers if r.status_code == 409]
    assert code(limited) == "workspace_limit"
    assert len(await tenants_of(ws.sessions, subject)) == 5
    assert len(directory.organizations) == 5


async def test_ac2_parallel_requests_with_one_key_converge(
    client: httpx.AsyncClient, ws: Workspace, directory: FakeOrganizationDirectory
) -> None:
    subject = person(directory)
    await known(ws.sessions, subject)
    key, payload = str(uuid.uuid4()), body()
    answers = await asyncio.gather(
        *(client.post(URL, json=payload, headers=headers(subject, key)) for _ in range(4))
    )
    created = [r for r in answers if r.status_code == 201]
    assert created, [r.text for r in answers]
    assert all(
        r.status_code == 201 or code(r) == "workspace_creation_in_progress" for r in answers
    ), [r.text for r in answers]
    assert len({r.json()["tenant_id"] for r in created}) == 1
    (tenant,) = await tenants_of(ws.sessions, subject)
    assert tenant.status == "active"
    assert len(directory.organizations) == 1
    assert len(await in_tenant(ws.sessions, tenant.id, Membership)) == 1
    assert len(await events(ws.sessions, tenant.id)) == 1


# ---------------------------------------------------------------- AC7


@pytest.mark.parametrize(
    ("change", "field"),
    [
        ({"name": " a "}, "name"),
        ({"country": "ZZ"}, "country"),
        ({"country": "IND"}, "country"),
        ({"base_currency": "XYZ"}, "base_currency"),
        ({"trade_roles": []}, "trade_roles"),
        ({"trade_roles": ["trader", "trader"]}, "trade_roles"),
        ({"trade_roles": ["merchant_trader"]}, "trade_roles"),
        ({"plan": "pro"}, "plan"),
        ({"name": "Visit https://example.test now"}, "name"),
        ({"name": "Acme <b>Exports</b>"}, "name"),
        ({"name": "www.acme-exports.com"}, "name"),
    ],
)
async def test_ac7_validation_names_the_field(
    client: httpx.AsyncClient,
    ws: Workspace,
    directory: FakeOrganizationDirectory,
    change: dict[str, Any],
    field: str,
) -> None:
    subject = person(directory)
    r = await client.post(URL, json=body(**change), headers=headers(subject))
    assert r.status_code == 422, r.text
    assert r.headers["content-type"].startswith("application/problem+json")
    assert any(field in e["loc"] for e in r.json()["errors"]), r.json()
    assert directory.organizations == {}
    assert await tenants_of(ws.sessions, subject) == []


# ---------------------------------------------------------------- AC8


async def test_ac8_creator_is_owner_others_have_no_access(
    client: httpx.AsyncClient, ws: Workspace, directory: FakeOrganizationDirectory
) -> None:
    subject = person(directory)
    r = await client.post(URL, json=body(), headers=headers(subject))
    assert r.status_code == 201, r.text
    org_id, tenant_id = r.json()["external_org_id"], r.json()["tenant_id"]

    me = await client.get("/api/v1/me", headers=auth(subject, org_id))
    assert me.status_code == 200, me.text
    assert me.json()["role"] == "owner"
    assert me.json()["tenant"]["id"] == tenant_id
    mine = await client.get("/api/v1/me/workspaces", headers=auth(subject, org_id))
    assert mine.status_code == 200, mine.text
    assert [(w["tenant_id"], w["role"]) for w in mine.json()] == [(tenant_id, "owner")]

    stranger = person(directory)  # known to Clerk, not a member of the new organization
    denied = await client.get("/api/v1/me", headers=auth(stranger, org_id))
    assert denied.status_code == 403, denied.text
    # The workspace of another tenant's owner is not reachable either.
    assert (await client.get("/api/v1/me", headers=auth(subject, ws.org))).status_code == 403

    before = len(directory.organizations)
    unknown = f"user_{uuid.uuid4().hex[:12]}"  # unknown to us and to the directory
    for bad in (
        {},
        {"Authorization": "Bearer not-a-token"},
        {"Authorization": "Bearer efk_live_0123456789abcdef0123456789abcdef"},
        auth(unknown),
    ):
        refused = await client.post(
            URL, json=body(), headers={**bad, "Idempotency-Key": str(uuid.uuid4())}
        )
        assert refused.status_code == 401, (bad, refused.text)
    assert len(directory.organizations) == before
    assert await user_id_of(ws.sessions, unknown) is None

    # A disabled account: 401, nothing created.
    async with system_session(ws.sessions) as s:
        user_id = await user_id_of(ws.sessions, subject)
        await s.execute(update(User).where(User.id == user_id).values(is_active=False))
    disabled = await client.post(URL, json=body(), headers=headers(subject))
    assert disabled.status_code == 401, disabled.text
    assert len(directory.organizations) == before
