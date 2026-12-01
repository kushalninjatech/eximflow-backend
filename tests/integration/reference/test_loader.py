"""`load_reference` against real Postgres: counts, idempotency, updates, and known entries."""

from __future__ import annotations

from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from app.core.config import Settings
from app.repositories.reference import UpsertResult
from app.seed.__main__ import seed_reference
from app.seed.reference import DATASETS, load_reference, read_all

EXPECTED = {table: len(rows) for table, rows in read_all().items()}


async def _count(s: AsyncSession, table: str) -> int:
    return int((await s.execute(text(f"SELECT count(*) FROM {table}"))).scalar_one())


async def test_first_load_inserts_every_row(first_load: dict[str, UpsertResult]) -> None:
    assert set(first_load) == {ds.table for ds in DATASETS}
    for table, result in first_load.items():
        assert result == UpsertResult(inserted=EXPECTED[table], updated=0, unchanged=0), table


async def test_row_counts_match_the_files(
    first_load: dict[str, UpsertResult], owner_sessions: async_sessionmaker[AsyncSession]
) -> None:
    async with owner_sessions() as s:
        counts = {table: await _count(s, table) for table in EXPECTED}
    assert counts == EXPECTED
    assert counts["ports"] > 5000
    assert counts["hs_headings"] == 1228


async def test_reload_changes_nothing(
    first_load: dict[str, UpsertResult], owner_sessions: async_sessionmaker[AsyncSession]
) -> None:
    async with owner_sessions() as s, s.begin():
        report = await load_reference(s)
    for table, result in report.items():
        assert result == UpsertResult(0, 0, EXPECTED[table]), table


async def test_reload_repairs_a_drifted_row(
    first_load: dict[str, UpsertResult], owner_sessions: async_sessionmaker[AsyncSession]
) -> None:
    async with owner_sessions() as s, s.begin():
        await s.execute(text("UPDATE currencies SET name = 'Drifted' WHERE code = 'EUR'"))
    async with owner_sessions() as s, s.begin():
        report = await load_reference(s)
    assert report["currencies"] == UpsertResult(0, 1, EXPECTED["currencies"] - 1)
    async with owner_sessions() as s:
        name = (await s.execute(text("SELECT name FROM currencies WHERE code = 'EUR'"))).scalar()
    assert name == "Euro"


async def test_seed_command_uses_the_owner_role(
    first_load: dict[str, UpsertResult], stack_settings: Settings
) -> None:
    report = await seed_reference(stack_settings)
    assert all(r.inserted == 0 and r.updated == 0 for r in report.values())


async def test_known_ports(
    first_load: dict[str, UpsertResult], owner_sessions: async_sessionmaker[AsyncSession]
) -> None:
    async with owner_sessions() as s:
        rows = (
            await s.execute(
                text(
                    "SELECT unlocode, country_code, is_seaport, latitude IS NOT NULL"
                    " FROM ports WHERE unlocode IN ('INNSA', 'DEHAM', 'USSAV') ORDER BY 1"
                )
            )
        ).all()
    assert [tuple(r) for r in rows] == [
        ("DEHAM", "DE", True, True),
        ("INNSA", "IN", True, True),
        ("USSAV", "US", True, True),
    ]


async def test_known_currencies_and_countries(
    first_load: dict[str, UpsertResult], owner_sessions: async_sessionmaker[AsyncSession]
) -> None:
    async with owner_sessions() as s:
        rows = await s.execute(
            text(
                "SELECT code, minor_units FROM currencies"
                " WHERE code IN ('USD', 'EUR', 'INR', 'JPY')"
            )
        )
        currencies = {code: minor for code, minor in rows.all()}
        india = (
            await s.execute(
                text("SELECT default_currency, eu_member FROM countries WHERE iso2 = 'IN'")
            )
        ).one()
        eu = (await s.execute(text("SELECT count(*) FROM countries WHERE eu_member"))).scalar()
    assert currencies == {"USD": 2, "EUR": 2, "INR": 2, "JPY": 0}
    assert tuple(india) == ("INR", False)
    assert eu == 27
