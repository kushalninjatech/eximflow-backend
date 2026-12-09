"""The staff organisation never becomes a workspace (#168 AC6): its organisation and membership
webhooks create nothing, user events still sync, and a staff token stays off `/api/v1`."""

from __future__ import annotations

import uuid
from typing import Any

import httpx
import pytest
from sqlalchemy import func, select
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from app.core.config import get_settings
from app.core.platform_ops_constants import OperatorRole
from app.db.session import system_session
from app.models.tenant import Tenant
from app.repositories.identity import AuthIdentityRepository, UserRepository
from app.services import platform_ops_service
from app.services.clerk_sync_service import ClerkSyncService
from app.services.platform_ops_service import staff_org_workspace
from tests.integration.conftest import Workspace
from tests.integration.ops.conftest import PersonFactory


async def _tenants(sessions: async_sessionmaker[AsyncSession], org: str) -> int:
    async with system_session(sessions) as s:
        stmt = select(func.count()).select_from(Tenant).where(Tenant.external_org_id == org)
        return int((await s.execute(stmt)).scalar_one())


async def test_ac6_staff_org_events_create_no_tenant(
    api_sessions: async_sessionmaker[AsyncSession], staff_org: str
) -> None:
    sync = ClerkSyncService(api_sessions, get_settings())
    tag = uuid.uuid4().hex[:10]
    subject = f"user_staff_{tag}"
    email = f"staff-{tag}@example.test"
    org: dict[str, Any] = {"id": staff_org, "name": "EximFlow staff", "created_by": subject}
    membership: dict[str, Any] = {
        "organization": org,
        "public_user_data": {
            "user_id": subject,
            "identifier": email,
            "first_name": "Synth",
            "last_name": "Staff",
        },
    }
    user: dict[str, Any] = {
        "id": subject,
        "email_addresses": [{"id": "idn_1", "email_address": email}],
        "primary_email_address_id": "idn_1",
        "first_name": "Synth",
        "last_name": "Staff",
    }

    assert await sync.handle("organization.created", org) is False
    assert await sync.handle("organization.updated", org) is False
    assert await sync.handle("organizationMembership.created", membership) is False
    assert await sync.handle("organizationMembership.updated", membership) is False
    assert await _tenants(api_sessions, staff_org) == 0
    async with system_session(api_sessions) as s:
        assert await UserRepository(s).get_by_email(email) is None  # membership made no user

    # The person's own events still sync: operators need a user and an identity.
    assert await sync.handle("user.created", user) is True
    async with system_session(api_sessions) as s:
        created = await UserRepository(s).get_by_email(email)
        assert created is not None
        identity = await AuthIdentityRepository(s).find("fake", subject)
        assert identity is not None
        assert identity.user_id == created.id
    assert await _tenants(api_sessions, staff_org) == 0

    # Any other organisation still becomes a workspace (the skip is exact).
    other = {"id": f"org_{tag}", "name": "Synthetic Exports", "created_by": subject}
    assert await sync.handle("organization.created", other) is True
    assert await _tenants(api_sessions, f"org_{tag}") == 1


async def test_ac6_staff_token_refused_on_tenant_api(
    client: httpx.AsyncClient,
    api_sessions: async_sessionmaker[AsyncSession],
    staff_org: str,
    make_person: PersonFactory,
) -> None:
    operator = await make_person(OperatorRole.OPERATOR)
    headers = operator.headers(staff_org)
    assert (await client.get("/ops/v1/me", headers=headers)).status_code == 200
    for path in ("/api/v1/me", "/api/v1/shipments", "/api/v1/parties"):
        r = await client.get(path, headers=headers)
        assert r.status_code == 403, (path, r.text)
        assert r.json()["details"] == {"code": "staff_org_not_a_workspace"}
    # Still true after the staff org's membership webhook arrives.
    sync = ClerkSyncService(api_sessions, get_settings())
    data = {
        "organization": {"id": staff_org, "name": "EximFlow staff"},
        "public_user_data": {"user_id": operator.subject, "identifier": operator.email},
    }
    assert await sync.handle("organizationMembership.created", data) is False
    assert (await client.get("/api/v1/me", headers=headers)).status_code == 403


async def test_ac6_workspace_carrying_the_staff_org_id_is_refused(
    client: httpx.AsyncClient,
    api_sessions: async_sessionmaker[AsyncSession],
    ws: Workspace,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Defence in depth: even if a tenant somehow carries the staff organisation's id, its
    members' tokens never act on `/api/v1`, and startup reports the tenant."""
    assert (await client.get("/api/v1/me", headers=ws.headers())).status_code == 200
    monkeypatch.setenv("OPS_STAFF_ORG_ID", ws.org)
    get_settings.cache_clear()
    try:
        for headers in (
            ws.headers(),
            {"Authorization": f"Bearer fake:{ws.org}:{ws.owner_subject}:mfa"},
        ):
            r = await client.get("/api/v1/me", headers=headers)
            assert r.status_code == 403, r.text
            assert r.json()["details"] == {"code": "staff_org_not_a_workspace"}
        warnings: list[tuple[str, dict[str, object]]] = []

        class _Log:
            def warning(self, event: str, **kw: object) -> None:
                warnings.append((event, kw))

        # The module logger may be cached by structlog; record its calls directly.
        monkeypatch.setattr(platform_ops_service, "log", _Log())
        found = await staff_org_workspace(api_sessions, get_settings())
        assert found == ws.tenant_id
        assert warnings == [
            ("staff_org_is_a_workspace", {"org": ws.org, "tenant_id": str(ws.tenant_id)})
        ]
    finally:
        monkeypatch.undo()
        get_settings.cache_clear()
    assert (await client.get("/api/v1/me", headers=ws.headers())).status_code == 200
    assert await staff_org_workspace(api_sessions, get_settings()) is None
