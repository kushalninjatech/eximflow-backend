"""Row-level security for every table of migration 0042: tenant B can't read, change, delete or
take tenant A's rows, even with direct SQL as the app role; the ops -> operations data migration;
and the workspace lookup function returns ids and roles only."""

from __future__ import annotations

import uuid

import httpx
import pytest
from sqlalchemy import text
from sqlalchemy.exc import DBAPIError
from sqlalchemy.ext.asyncio import AsyncEngine

from app.core.constants import ActorType
from app.core.tenancy import TenantContext
from app.db.session import tenant_session
from tests.access_support import IEC, IN_ACCOUNT
from tests.integration.access.test_bank_accounts import supplier, supplier_account
from tests.integration.conftest import Workspace

API = "/api/v1"
TABLES = (
    "invitations",
    "company_registrations",
    "company_bank_accounts",
    "party_bank_accounts",
    "payment_terms",
    "approval_limit_settings",
)


def _ctx(ws: Workspace) -> TenantContext:
    return TenantContext(tenant_id=ws.tenant_id, actor_type=ActorType.SYSTEM)


@pytest.fixture
async def filled(client: httpx.AsyncClient, ws: Workspace) -> Workspace:
    """A row in every new table for `ws`."""
    h = ws.headers()
    calls = [
        ("POST", f"{API}/workspace/invitations", {"email": "rls@example.test", "role": "sales"}),
        ("POST", f"{API}/registrations", {"type_code": "IEC", "number": IEC}),
        ("POST", f"{API}/bank-accounts", {
            "label": "USD", "currency": "USD", "country": "IN", "account_holder": "Synthetic",
            "bank_name": "Synthetic Bank", "account_number": IN_ACCOUNT,
        }),
        ("POST", f"{API}/payment-terms", {
            "name": "LC", "components": [{"kind": "lc_sight", "percent": "100"}],
        }),
    ]  # fmt: skip
    for method, url, body in calls:
        r = await client.request(method, url, json=body, headers=h)
        assert r.status_code == 201, r.text
    party_id = await supplier(client, ws)
    r = await client.post(
        f"{API}/parties/{party_id}/bank-accounts", json=supplier_account(), headers=h
    )
    assert r.status_code == 201, r.text
    r = await client.put(
        f"{API}/settings/approval-limits", json={}, headers={**h, "If-Match": 'W/"0"'}
    )
    assert r.status_code == 200, r.text
    return ws


@pytest.mark.parametrize("table", TABLES)
async def test_tenant_sees_only_its_rows(
    filled: Workspace, other_ws: Workspace, table: str
) -> None:
    async with tenant_session(_ctx(filled), filled.sessions) as s:
        mine = (await s.execute(text(f"SELECT count(*) FROM {table}"))).scalar_one()
    async with tenant_session(_ctx(other_ws), other_ws.sessions) as s:
        theirs = (await s.execute(text(f"SELECT count(*) FROM {table}"))).scalar_one()
        updated = (
            await s.execute(text(f"UPDATE {table} SET updated_at = now() RETURNING id"))
        ).all()
        deleted = (await s.execute(text(f"DELETE FROM {table} RETURNING id"))).all()
    assert mine >= 1
    assert theirs == 0
    assert updated == []
    assert deleted == []


@pytest.mark.parametrize("table", TABLES)
async def test_cannot_move_rows_into_another_tenant(filled: Workspace, table: str) -> None:
    with pytest.raises(DBAPIError, match="row-level security"):
        async with tenant_session(_ctx(filled), filled.sessions) as s:
            await s.execute(text(f"UPDATE {table} SET tenant_id = :other"), {"other": uuid.uuid4()})


async def test_cannot_insert_for_another_tenant(filled: Workspace, other_ws: Workspace) -> None:
    with pytest.raises(DBAPIError, match="row-level security"):
        async with tenant_session(_ctx(other_ws), other_ws.sessions) as s:
            await s.execute(
                text(
                    "INSERT INTO payment_terms (id, tenant_id, name, components, description,"
                    " version) VALUES (:id, :t, 'x', '[]', 'x', 1)"
                ),
                {"id": uuid.uuid4(), "t": filled.tenant_id},
            )


@pytest.mark.parametrize("table", TABLES)
async def test_app_role_sees_nothing_without_a_tenant(
    filled: Workspace, app_engine: AsyncEngine, table: str
) -> None:
    async with app_engine.connect() as conn:
        assert (await conn.execute(text(f"SELECT count(*) FROM {table}"))).scalar_one() == 0


async def test_user_workspaces_returns_ids_and_roles_only(
    ws: Workspace, app_engine: AsyncEngine
) -> None:
    async with app_engine.connect() as conn:
        rows = (
            (await conn.execute(text("SELECT * FROM user_workspaces(:u)"), {"u": ws.owner_id}))
            .mappings()
            .all()
        )
    assert [dict(r) for r in rows] == [
        {"tenant_id": ws.tenant_id, "role": "owner", "status": "active"}
    ]


async def test_role_constraint_accepts_new_roles_and_refuses_ops(
    ws: Workspace, owner_engine: AsyncEngine
) -> None:
    async with owner_engine.connect() as conn:
        check = (
            await conn.execute(
                text(
                    "SELECT pg_get_constraintdef(oid) FROM pg_constraint"
                    " WHERE conname = 'ck_memberships_role_valid'"
                )
            )
        ).scalar_one()
    for role in ("sales", "operations", "purchasing"):
        assert f"'{role}'" in check
    assert "'ops'" not in check
