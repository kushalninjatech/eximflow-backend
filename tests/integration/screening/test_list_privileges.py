"""Who may write the global list tables (ADR 0234 §2): not the app role itself, only its list
writer role after `SET LOCAL ROLE`, which only the ingestion transaction does. Tenant requests
still read the lists."""

from __future__ import annotations

import httpx
import pytest
from sqlalchemy import text
from sqlalchemy.exc import DBAPIError
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from app.db.rls import SCREENING_LISTS_ROLE
from app.services.screening.ingestion import ScreeningListIngestion
from tests.integration.conftest import Workspace
from tests.integration.screening.conftest import API, load, new_party, ok

pytestmark = pytest.mark.integration

TABLES = ("screening_list_versions", "screening_list_entries", "screening_list_names")
WRITES = (
    "INSERT INTO {t} SELECT * FROM {t} WHERE false",
    "UPDATE {t} SET id = id WHERE false",
    "DELETE FROM {t} WHERE false",
)


async def _run(sessions: async_sessionmaker[AsyncSession], *sql: str) -> None:
    async with sessions() as s, s.begin():
        for statement in sql:
            await s.execute(text(statement))


@pytest.mark.parametrize("table", TABLES)
@pytest.mark.parametrize("write", WRITES)
async def test_the_app_role_cannot_write_list_tables(
    app_sessions: async_sessionmaker[AsyncSession], table: str, write: str
) -> None:
    with pytest.raises(DBAPIError, match="permission denied"):
        await _run(app_sessions, write.format(t=table))


@pytest.mark.parametrize("table", TABLES)
async def test_the_app_role_reads_list_tables(
    app_sessions: async_sessionmaker[AsyncSession], table: str
) -> None:
    await _run(app_sessions, f"SELECT count(*) FROM {table}")


@pytest.mark.parametrize("table", TABLES)
@pytest.mark.parametrize("write", WRITES)
async def test_the_writer_role_writes_list_tables_after_set_role(
    app_sessions: async_sessionmaker[AsyncSession], table: str, write: str
) -> None:
    await _run(app_sessions, f"SET LOCAL ROLE {SCREENING_LISTS_ROLE}", write.format(t=table))


async def test_the_writer_role_sees_no_tenant_data(
    app_sessions: async_sessionmaker[AsyncSession],
) -> None:
    with pytest.raises(DBAPIError, match="permission denied"):
        await _run(app_sessions, f"SET LOCAL ROLE {SCREENING_LISTS_ROLE}", "SELECT 1 FROM parties")


async def test_the_role_lasts_only_for_its_transaction(
    app_sessions: async_sessionmaker[AsyncSession],
) -> None:
    async with app_sessions() as s:
        async with s.begin():
            await s.execute(text(f"SET LOCAL ROLE {SCREENING_LISTS_ROLE}"))
            assert (await s.execute(text("SELECT current_user"))).scalar_one() == (
                SCREENING_LISTS_ROLE
            )
        async with s.begin():
            assert (await s.execute(text("SELECT current_user"))).scalar_one() == "eximflow_app"


async def test_ingestion_loads_and_tenant_requests_read(
    client: httpx.AsyncClient, ws: Workspace, ingestion: ScreeningListIngestion
) -> None:
    report = await load(ingestion)
    assert report.outcome == "created"
    lists = ok(await client.get(f"{API}/screening-lists", headers=ws.headers()))
    fake = next(x for x in lists["lists"] if x["list_code"] == "fake")
    assert fake["current"]["id"] == str(report.version_id)
    party = await new_party(client, ws, "Zorvanthe Petrotrade")
    page = ok(await client.get(f"{API}/parties/{party['id']}/screenings", headers=ws.headers()))
    assert page["items"][0]["status"] == "potential_match"
