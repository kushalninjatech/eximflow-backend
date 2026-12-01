"""The app role reads reference data but can never change it."""

from __future__ import annotations

import pytest
from sqlalchemy import text
from sqlalchemy.exc import DBAPIError
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from app.core.tenancy import TenantContext
from app.db.session import system_session, tenant_session
from app.models.reference import REFERENCE_TABLES
from app.repositories.reference import UpsertResult

WRITES = {
    "insert": "INSERT INTO currencies (code, name) VALUES ('ZZZ', 'Smuggled')",
    "update": "UPDATE currencies SET name = 'Changed' WHERE code = 'USD'",
    "delete": "DELETE FROM ports WHERE unlocode = 'DEHAM'",
    "truncate": "TRUNCATE hs_headings",
}


@pytest.mark.parametrize("table", REFERENCE_TABLES)
async def test_app_role_can_read_every_table(
    table: str,
    first_load: dict[str, UpsertResult],
    app_sessions: async_sessionmaker[AsyncSession],
) -> None:
    async with system_session(app_sessions) as s:
        count = (await s.execute(text(f"SELECT count(*) FROM {table}"))).scalar_one()
    assert count == first_load[table].inserted


async def test_reference_rows_are_visible_inside_a_tenant_transaction_too(
    first_load: dict[str, UpsertResult],
    app_sessions: async_sessionmaker[AsyncSession],
    tenant_a: TenantContext,
) -> None:
    async with tenant_session(tenant_a, app_sessions) as s:
        name = (await s.execute(text("SELECT name FROM ports WHERE unlocode = 'DEHAM'"))).scalar()
    assert name == "Hamburg"


@pytest.mark.parametrize("sql", WRITES.values(), ids=WRITES.keys())
async def test_app_role_cannot_write(
    sql: str,
    first_load: dict[str, UpsertResult],
    app_sessions: async_sessionmaker[AsyncSession],
) -> None:
    with pytest.raises(DBAPIError, match="permission denied"):
        async with system_session(app_sessions) as s:
            await s.execute(text(sql))
