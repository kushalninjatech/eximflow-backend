"""Sign-up screening against the dated list of restricted jurisdictions (ADR 0120): refused
workspaces are never created (and logged), review matches are flagged, profile changes are
screened, the daily re-screen flags existing workspaces. Nothing is deleted."""

from __future__ import annotations

import uuid
from typing import Any

import httpx
import pytest
from sqlalchemy import select, text
from sqlalchemy.ext.asyncio import AsyncEngine, AsyncSession, async_sessionmaker

from app.core.config import get_settings
from app.core.exceptions import JurisdictionRestrictedError
from app.db.session import system_session
from app.models.screening import SignupScreening
from app.models.tenant import Tenant
from app.services.clerk_sync_service import ClerkSyncService
from app.services.screening_service import ScreeningService
from tests.integration.access.conftest import API
from tests.integration.conftest import Workspace, WorkspaceFactory

pytestmark = pytest.mark.asyncio
Sessions = async_sessionmaker[AsyncSession]


async def log_rows(sessions: Sessions, **where: Any) -> list[SignupScreening]:
    async with system_session(sessions) as s:
        stmt = select(SignupScreening).order_by(SignupScreening.created_at)
        for column, value in where.items():
            stmt = stmt.where(getattr(SignupScreening, column) == value)
        return list((await s.execute(stmt)).scalars())


async def tenant(sessions: Sessions, tenant_id: uuid.UUID) -> Tenant:
    async with system_session(sessions) as s:
        row = await s.get(Tenant, tenant_id)
        assert row is not None
        return row


async def audit_summaries(owner_engine: AsyncEngine, ws: Workspace) -> list[str]:
    async with owner_engine.connect() as conn:
        await conn.execute(
            text("SELECT set_config('app.tenant_id', :t, true)"), {"t": str(ws.tenant_id)}
        )
        rows = await conn.execute(
            text("SELECT summary FROM audit_log WHERE summary LIKE '%sanctions review%'")
        )
        return list(rows.scalars())


# ---------------------------------------------------------------- new workspaces


@pytest.mark.parametrize("country", ["IR", "CU", "KP", "RU"])
async def test_a_workspace_in_a_refused_jurisdiction_is_never_created(
    make_workspace: WorkspaceFactory, api_sessions: Sessions, country: str
) -> None:
    with pytest.raises(JurisdictionRestrictedError) as err:
        await make_workspace(country=country, currency="USD")
    assert err.value.details is not None
    assert err.value.details["code"] == "jurisdiction_restricted"
    assert err.value.details["jurisdiction"] == country
    assert err.value.details["list_version"] == "2026-12-02"
    refused = [
        r for r in await log_rows(api_sessions, country=country, decision="refused")
        if r.workspace_id is None
    ]  # fmt: skip
    assert refused, "the refusal is logged"
    assert refused[-1].source == "signup"
    assert refused[-1].action == "refuse"
    async with system_session(api_sessions) as s:
        names = (await s.execute(select(Tenant.country))).scalars().all()
    assert country not in names


async def test_a_review_jurisdiction_is_created_and_flagged(
    make_workspace: WorkspaceFactory, api_sessions: Sessions, client: httpx.AsyncClient
) -> None:
    ws = await make_workspace(country="BY", currency="BYN", fiscal_year_start_month=1)
    t = await tenant(api_sessions, ws.tenant_id)
    assert (t.screening_status, t.screening_jurisdiction) == ("review", "BY")
    assert t.screening_list_version is not None
    rows = await log_rows(api_sessions, workspace_id=ws.tenant_id)
    assert [(r.decision, r.source, r.jurisdiction) for r in rows] == [("review", "signup", "BY")]
    # Flagged, not blocked.
    assert (await client.get(f"{API}/me", headers=ws.headers())).status_code == 200


async def test_clear_jurisdictions_are_not_logged(
    make_workspace: WorkspaceFactory, api_sessions: Sessions
) -> None:
    ws = await make_workspace(country="AE", currency="AED", fiscal_year_start_month=1)
    assert (await tenant(api_sessions, ws.tenant_id)).screening_status == "clear"
    assert await log_rows(api_sessions, workspace_id=ws.tenant_id) == []


async def test_a_refused_auth_provider_organization_gets_a_clear_403(
    client: httpx.AsyncClient, api_sessions: Sessions
) -> None:
    tag = uuid.uuid4().hex[:10]
    org_id, subject = f"org_{tag}", f"user_{tag}"
    sync = ClerkSyncService(api_sessions, get_settings())
    org = {
        "id": org_id,
        "name": "Synthetic Havana Traders",
        "created_by": subject,
        "public_metadata": {"country": "CU"},
    }
    assert await sync.handle("organization.created", org) is False
    # Later events for the same organization neither create it nor log it again.
    assert await sync.handle("organization.updated", org) is False
    assert await sync.handle(
        "user.created",
        {
            "id": subject,
            "email_addresses": [{"id": "e1", "email_address": f"{tag}@example.test"}],
            "primary_email_address_id": "e1",
            "first_name": "Synth",
        },
    )
    assert (
        await sync.handle(
            "organizationMembership.created",
            {
                "organization": org,
                "public_user_data": {"user_id": subject, "identifier": f"{tag}@example.test"},
            },
        )
        is False
    )
    rows = await log_rows(api_sessions, external_org_id=org_id)
    assert [(r.decision, r.source, r.jurisdiction) for r in rows] == [
        ("refused", "auth_webhook", "CU")
    ]
    async with system_session(api_sessions) as s:
        found = await s.execute(select(Tenant).where(Tenant.external_org_id == org_id))
        assert found.scalar_one_or_none() is None
    r = await client.get(f"{API}/me", headers={"Authorization": f"Bearer fake:{org_id}:{subject}"})
    assert r.status_code == 403
    assert r.json()["details"] == {"code": "workspace_refused"}
    assert "sanctions" in r.json()["detail"]


# ---------------------------------------------------------------- company profile


async def test_moving_the_company_into_a_refused_jurisdiction_is_403_and_flags_it(
    client: httpx.AsyncClient,
    ws: Workspace,
    api_sessions: Sessions,
    owner_engine: AsyncEngine,
) -> None:
    r = await client.patch(f"{API}/workspace", json={"country": "IR"}, headers=ws.headers())
    assert r.status_code == 403
    assert r.json()["details"]["code"] == "jurisdiction_restricted"
    assert "Iran" in r.json()["detail"]
    t = await tenant(api_sessions, ws.tenant_id)
    assert t.country == "IN"  # unchanged
    assert (t.screening_status, t.screening_jurisdiction) == ("review", "IR")
    rows = await log_rows(api_sessions, workspace_id=ws.tenant_id)
    assert [(r.decision, r.source) for r in rows] == [("review", "profile")]
    assert await audit_summaries(owner_engine, ws) == [
        "Workspace flagged for a sanctions review: Iran"
    ]
    # Flagged, not blocked: the workspace keeps working.
    assert (await client.get(f"{API}/parties", headers=ws.headers())).status_code == 200


async def test_a_refused_region_in_the_registered_address_is_403(
    client: httpx.AsyncClient, ws: Workspace
) -> None:
    address = {"line1": "1 Synthetic St", "city": "Simferopol", "region": "Crimea", "country": "UA"}
    r = await client.patch(
        f"{API}/workspace", json={"registered_address": address}, headers=ws.headers()
    )
    assert r.status_code == 403
    assert r.json()["details"]["jurisdiction"] == "UA-43"


async def test_a_review_region_goes_through_flagged(
    client: httpx.AsyncClient, ws: Workspace, api_sessions: Sessions
) -> None:
    address = {
        "line1": "1 Synthetic St",
        "city": "Kramatorsk",
        "region": "Donetsk Oblast",
        "country": "UA",
    }
    r = await client.patch(
        f"{API}/workspace",
        json={"country": "UA", "base_currency": "UAH", "registered_address": address},
        headers=ws.headers(),
    )
    assert r.status_code == 200, r.text
    assert r.json()["country"] == "UA"
    t = await tenant(api_sessions, ws.tenant_id)
    assert (t.screening_status, t.screening_jurisdiction) == ("review", "UA-14")
    # The same answer again isn't logged twice.
    r = await client.patch(
        f"{API}/workspace", json={"registered_address": address}, headers=ws.headers()
    )
    assert r.status_code == 200
    assert len(await log_rows(api_sessions, workspace_id=ws.tenant_id)) == 1


# ---------------------------------------------------------------- daily re-screen


async def test_rescreen_flags_existing_workspaces_and_never_clears(
    ws: Workspace, other_ws: Workspace, api_sessions: Sessions, owner_sessions: Sessions
) -> None:
    # A workspace that got a listed address before the list changed (written directly).
    async with owner_sessions() as s, s.begin():
        await s.execute(
            text("UPDATE tenants SET registered_address = CAST(:a AS jsonb) WHERE id = :t"),
            {
                "a": '{"line1": "1 Synthetic St", "city": "Sevastopol", "country": "UA"}',
                "t": ws.tenant_id,
            },
        )
    report = await ScreeningService(api_sessions).rescreen_all()
    assert ws.tenant_id in report.flagged
    assert other_ws.tenant_id not in report.flagged
    t = await tenant(api_sessions, ws.tenant_id)
    assert (t.screening_status, t.screening_jurisdiction) == ("review", "UA-40")
    rows = await log_rows(api_sessions, workspace_id=ws.tenant_id)
    assert [(r.decision, r.source) for r in rows] == [("review", "rescreen")]
    # Idempotent: a second run flags nothing new; nothing is ever cleared automatically.
    again = await ScreeningService(api_sessions).rescreen_all()
    assert ws.tenant_id not in again.flagged
    assert (await tenant(api_sessions, ws.tenant_id)).screening_status == "review"
    assert (await tenant(api_sessions, other_ws.tenant_id)).screening_status == "clear"


async def test_a_person_s_clearance_holds_for_that_jurisdiction_only(
    ws: Workspace, api_sessions: Sessions, owner_sessions: Sessions
) -> None:
    async def set_tenant(sql: str, **params: Any) -> None:
        async with owner_sessions() as s, s.begin():
            await s.execute(text(sql), {"t": ws.tenant_id, **params})

    address = (
        '{"line1": "1 Synthetic St", "city": "Kramatorsk", "region": "Donetsk", "country": "UA"}'
    )
    await set_tenant(
        "UPDATE tenants SET country = 'UA', registered_address = CAST(:a AS jsonb) WHERE id = :t",
        a=address,
    )
    assert ws.tenant_id in (await ScreeningService(api_sessions).rescreen_all()).flagged
    # The review found Kramatorsk is government-controlled: a person clears it.
    await set_tenant("UPDATE tenants SET screening_status = 'cleared' WHERE id = :t")
    assert ws.tenant_id not in (await ScreeningService(api_sessions).rescreen_all()).flagged
    assert (await tenant(api_sessions, ws.tenant_id)).screening_status == "cleared"
    # A different listed jurisdiction flags it again.
    await set_tenant(
        "UPDATE tenants SET registered_address = CAST(:a AS jsonb) WHERE id = :t",
        a=address.replace("Kramatorsk", "Sevastopol").replace("Donetsk", "Sevastopol"),
    )
    assert ws.tenant_id in (await ScreeningService(api_sessions).rescreen_all()).flagged
    t = await tenant(api_sessions, ws.tenant_id)
    assert (t.screening_status, t.screening_jurisdiction) == ("review", "UA-40")


async def test_the_app_role_cannot_change_or_delete_the_log(api_sessions: Sessions) -> None:
    from sqlalchemy.exc import ProgrammingError

    for statement in (
        "UPDATE signup_screenings SET decision = 'review'",
        "DELETE FROM signup_screenings",
    ):
        with pytest.raises(ProgrammingError):
            async with api_sessions() as s, s.begin():
                await s.execute(text(statement))
