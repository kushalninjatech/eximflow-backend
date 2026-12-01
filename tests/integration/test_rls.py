"""Tenant isolation at the database layer (ADR 0006). M1 extends this to every table."""

from __future__ import annotations

import uuid
from collections.abc import AsyncIterator

import pytest
from sqlalchemy import text
from sqlalchemy.exc import DBAPIError
from sqlalchemy.ext.asyncio import AsyncEngine, AsyncSession, async_sessionmaker

from app.core.tenancy import TenantContext
from app.db.rls import tenant_rls_sql
from app.db.session import system_session, tenant_session

TABLE = "rls_probe"


@pytest.fixture(scope="module")
async def probe_table(owner_engine: AsyncEngine) -> AsyncIterator[str]:
    async with owner_engine.begin() as conn:
        await conn.execute(
            text(f"CREATE TABLE {TABLE} (id uuid PRIMARY KEY, tenant_id uuid NOT NULL, label text)")
        )
        for stmt in tenant_rls_sql(TABLE):
            await conn.execute(text(stmt))
    yield TABLE
    async with owner_engine.begin() as conn:
        await conn.execute(text(f"DROP TABLE {TABLE}"))


async def _insert(s: AsyncSession, tenant_id: uuid.UUID, label: str) -> None:
    await s.execute(
        text(f"INSERT INTO {TABLE} (id, tenant_id, label) VALUES (:id, :t, :l)"),
        {"id": uuid.uuid4(), "t": tenant_id, "l": label},
    )


async def _labels(s: AsyncSession) -> set[str]:
    return set((await s.execute(text(f"SELECT label FROM {TABLE}"))).scalars())


async def test_tenants_only_see_their_rows(
    probe_table: str,
    app_sessions: async_sessionmaker[AsyncSession],
    tenant_a: TenantContext,
    tenant_b: TenantContext,
) -> None:
    async with tenant_session(tenant_a, app_sessions) as s:
        await _insert(s, tenant_a.tenant_id, "a-row")
    async with tenant_session(tenant_b, app_sessions) as s:
        await _insert(s, tenant_b.tenant_id, "b-row")

    async with tenant_session(tenant_a, app_sessions) as s:
        assert await _labels(s) == {"a-row"}
    async with tenant_session(tenant_b, app_sessions) as s:
        assert await _labels(s) == {"b-row"}


async def test_no_tenant_means_no_rows_even_on_a_reused_connection(
    probe_table: str,
    app_sessions: async_sessionmaker[AsyncSession],
    tenant_a: TenantContext,
) -> None:
    # pool_size=1: the next transaction reuses the connection the tenant one used.
    async with tenant_session(tenant_a, app_sessions) as s:
        await _insert(s, tenant_a.tenant_id, "visible-to-a")
    async with system_session(app_sessions) as s:
        assert await _labels(s) == set()


async def test_cannot_write_rows_for_another_tenant(
    probe_table: str,
    app_sessions: async_sessionmaker[AsyncSession],
    tenant_a: TenantContext,
    tenant_b: TenantContext,
) -> None:
    with pytest.raises(DBAPIError, match="row-level security"):
        async with tenant_session(tenant_a, app_sessions) as s:
            await _insert(s, tenant_b.tenant_id, "smuggled")


async def test_app_role_cannot_switch_rls_off(
    probe_table: str, app_sessions: async_sessionmaker[AsyncSession], tenant_a: TenantContext
) -> None:
    with pytest.raises(DBAPIError, match="row-level security"):  # noqa: PT012 - needs the session
        async with tenant_session(tenant_a, app_sessions) as s:
            await s.execute(text("SET LOCAL row_security = off"))
            await _labels(s)


async def test_forced_rls_applies_to_the_owner_too(
    probe_table: str, owner_engine: AsyncEngine
) -> None:
    async with owner_engine.begin() as conn:
        rows = (await conn.execute(text(f"SELECT count(*) FROM {TABLE}"))).scalar_one()
    assert rows == 0


async def test_app_role_has_no_bypass(app_engine: AsyncEngine) -> None:
    async with app_engine.connect() as conn:
        flags = (
            await conn.execute(
                text("SELECT rolsuper, rolbypassrls FROM pg_roles WHERE rolname = current_user")
            )
        ).one()
    assert tuple(flags) == (False, False)
