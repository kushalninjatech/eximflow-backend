"""Migration 0771 (#639): `to_postal_code` varchar(16), `to_region` varchar(6) with the ISO 3166-2
CHECK and `distance_km` integer >= 0 on `inland_trips`, all NULL. Upgrade and downgrade with a trip
row: values set after the upgrade are dropped by the downgrade and read NULL after the re-upgrade.
Runs on its own fresh database; the row is seeded as the superuser with foreign-key triggers off.
Synthetic data only."""

from __future__ import annotations

import asyncio
import uuid
from collections.abc import Iterator
from typing import Any

import pytest
from alembic import command
from alembic.config import Config
from alembic.script import ScriptDirectory
from pydantic import SecretStr
from sqlalchemy import text
from sqlalchemy.exc import DBAPIError
from sqlalchemy.ext.asyncio import create_async_engine

from app.core.config import Settings
from tests.integration.test_migrations import ROOT, _admin, _with_db

REVISION = "0771"
# The migration's parent, read from the script so the test follows a re-chain at merge.
_SCRIPT = ScriptDirectory(str(ROOT / "alembic")).get_revision(REVISION)
assert _SCRIPT is not None
PARENT = str(_SCRIPT.down_revision)
TABLE = "inland_trips"
COLUMNS = ("to_postal_code", "to_region", "distance_km")
TENANT = uuid.UUID("01890000-0000-7000-8000-0000000771aa")


@pytest.fixture(scope="module")
def db(stack_settings: Settings) -> Iterator[tuple[Config, str]]:
    name = f"mig0771_{uuid.uuid4().hex[:8]}"
    superuser = _with_db(
        stack_settings.postgres_migrate_dsn,
        user="postgres",
        password="postgres",
        database="postgres",
    )
    asyncio.run(_admin(superuser, f"CREATE DATABASE {name} OWNER eximflow_owner"))
    target_super = _with_db(
        stack_settings.postgres_migrate_dsn, user="postgres", password="postgres", database=name
    )
    asyncio.run(
        _admin(
            target_super,
            "ALTER SCHEMA public OWNER TO eximflow_owner",
            "GRANT USAGE ON SCHEMA public TO eximflow_app",
            "REVOKE CREATE ON SCHEMA public FROM PUBLIC",
        )
    )
    cfg = Config(str(ROOT / "alembic.ini"))
    cfg.attributes["dsn"] = SecretStr(
        _with_db(
            stack_settings.postgres_migrate_dsn,
            user="eximflow_owner",
            password="eximflow_owner",
            database=name,
        )
    )
    yield cfg, target_super
    asyncio.run(_admin(superuser, f"DROP DATABASE IF EXISTS {name} WITH (FORCE)"))


async def _run(dsn: str, sql: str, params: dict[str, Any]) -> list[Any]:
    engine = create_async_engine(dsn)
    try:
        async with engine.begin() as conn:
            await conn.execute(text("SET LOCAL session_replication_role = replica"))
            result = await conn.execute(text(sql), params)
            return list(result.all()) if result.returns_rows else []
    finally:
        await engine.dispose()


def run(dsn: str, sql: str, **params: Any) -> list[Any]:
    return asyncio.run(_run(dsn, sql, params))


def columns(dsn: str) -> dict[str, tuple[str, int | None, bool]]:
    rows = run(
        dsn,
        "SELECT column_name, data_type, character_maximum_length, is_nullable = 'YES'"
        " FROM information_schema.columns WHERE table_name = :t AND column_name = ANY(:c)",
        t=TABLE,
        c=list(COLUMNS),
    )
    return {str(r[0]): (str(r[1]), r[2], bool(r[3])) for r in rows}


def check_names(dsn: str) -> set[str]:
    rows = run(
        dsn,
        "SELECT conname FROM pg_constraint WHERE conrelid = CAST(:t AS regclass)"
        " AND contype = 'c' AND (conname LIKE '%to_region%' OR conname LIKE '%distance_km%')",
        t=TABLE,
    )
    return {str(r[0]) for r in rows}


def seed(dsn: str) -> uuid.UUID:
    trip = uuid.uuid4()
    run(
        dsn,
        "INSERT INTO inland_trips (id, tenant_id, shipment_id, leg, transporter_name, from_place,"
        " to_place, status, version) VALUES (:id, :t, :s, 'pre_carriage', 'Synthetic Roadways',"
        " 'Synthetic works', 'Synthetic port', 'planned', 1)",
        id=trip,
        t=TENANT,
        s=uuid.uuid4(),
    )
    return trip


def values(dsn: str, trip: uuid.UUID) -> tuple[Any, ...]:
    [row] = run(dsn, f"SELECT {', '.join(COLUMNS)} FROM {TABLE} WHERE id = :id", id=trip)
    return tuple(row)


def test_ac6_round_trip(db: tuple[Config, str]) -> None:
    cfg, su = db
    command.upgrade(cfg, PARENT)
    assert columns(su) == {}
    trip = seed(su)

    command.upgrade(cfg, REVISION)
    assert columns(su) == {
        "to_postal_code": ("character varying", 16, True),
        "to_region": ("character varying", 6, True),
        "distance_km": ("integer", None, True),
    }
    assert check_names(su) == {
        "ck_inland_trips_to_region_format",
        "ck_inland_trips_distance_km_non_negative",
    }
    assert values(su, trip) == (None, None, None)  # existing trips: not stated
    run(
        su,
        f"UPDATE {TABLE} SET to_postal_code = '361 008', to_region = 'IN-GJ', distance_km = 312"
        " WHERE id = :id",
        id=trip,
    )
    assert values(su, trip) == ("361 008", "IN-GJ", 312)
    for bad in ("to_region = 'Gujarat'", "to_region = 'in-gj'", "distance_km = -1"):
        with pytest.raises(DBAPIError):
            run(su, f"UPDATE {TABLE} SET {bad} WHERE id = :id", id=trip)
    run(su, f"UPDATE {TABLE} SET distance_km = 0, to_region = 'IN-DH' WHERE id = :id", id=trip)

    command.downgrade(cfg, PARENT)
    assert columns(su) == {}
    assert check_names(su) == set()
    assert run(su, f"SELECT count(*) FROM {TABLE} WHERE id = :id", id=trip) == [(1,)]

    command.upgrade(cfg, REVISION)
    assert values(su, trip) == (None, None, None)
    command.upgrade(cfg, "heads")
    script = ScriptDirectory(str(ROOT / "alembic"))
    assert len(script.get_heads()) == 1
