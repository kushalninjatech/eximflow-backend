"""Migration 0849 (#640, ADR 0745): `tax_rate_pct` NUMERIC(7,4) NULL with a 0..100 CHECK on
`shipment_lines` and `sales_order_lines`. Upgrade and downgrade with rows in both tables: a rate
set after the upgrade is dropped by the downgrade and reads NULL after the re-upgrade. Runs on its
own fresh database; rows are seeded as the superuser with foreign-key triggers off (only the two
line tables matter here). Synthetic data only."""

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

REVISION = "0849"
# The migration's parent, read from the script so the test follows a re-chain at merge.
_SCRIPT = ScriptDirectory(str(ROOT / "alembic")).get_revision(REVISION)
assert _SCRIPT is not None
PARENT = str(_SCRIPT.down_revision)
TABLES = ("shipment_lines", "sales_order_lines")
TENANT = uuid.UUID("01890000-0000-7000-8000-0000000849aa")


@pytest.fixture(scope="module")
def db(stack_settings: Settings) -> Iterator[tuple[Config, str]]:
    name = f"mig0849_{uuid.uuid4().hex[:8]}"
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


def column(dsn: str, table: str) -> tuple[str, int, int, bool] | None:
    rows = run(
        dsn,
        "SELECT data_type, numeric_precision, numeric_scale, is_nullable = 'YES'"
        " FROM information_schema.columns WHERE table_name = :t AND column_name = 'tax_rate_pct'",
        t=table,
    )
    return tuple(rows[0]) if rows else None


def check_names(dsn: str, table: str) -> set[str]:
    rows = run(
        dsn,
        "SELECT conname FROM pg_constraint WHERE conrelid = CAST(:t AS regclass)"
        " AND contype = 'c' AND conname LIKE '%tax_rate_pct%'",
        t=table,
    )
    return {str(r[0]) for r in rows}


def seed(dsn: str) -> dict[str, uuid.UUID]:
    ids = {table: uuid.uuid4() for table in TABLES}
    run(
        dsn,
        "INSERT INTO shipment_lines (id, tenant_id, shipment_id, line_no, description, quantity,"
        " quantity_unit) VALUES (:id, :t, :s, 1, 'Acetone (synthetic)', 1000, 'KGM')",
        id=ids["shipment_lines"],
        t=TENANT,
        s=uuid.uuid4(),
    )
    run(
        dsn,
        "INSERT INTO sales_order_lines (id, tenant_id, sales_order_id, product_id, line_no,"
        " description, quantity, unit, discount_pct, cancelled_qty, opening_shipped_qty)"
        " VALUES (:id, :t, :so, :p, 1, 'Acetone (synthetic)', 1000, 'KGM', 0, 0, 0)",
        id=ids["sales_order_lines"],
        t=TENANT,
        so=uuid.uuid4(),
        p=uuid.uuid4(),
    )
    return ids


def rate(dsn: str, table: str, row: uuid.UUID) -> Any:
    [(value,)] = run(dsn, f"SELECT tax_rate_pct FROM {table} WHERE id = :id", id=row)
    return value


def test_ac6_round_trip(db: tuple[Config, str]) -> None:
    cfg, su = db
    command.upgrade(cfg, PARENT)
    for table in TABLES:
        assert column(su, table) is None
    ids = seed(su)

    command.upgrade(cfg, REVISION)
    for table in TABLES:
        assert column(su, table) == ("numeric", 7, 4, True)
        assert check_names(su, table) == {f"ck_{table}_tax_rate_pct_range"}
        assert rate(su, table, ids[table]) is None  # existing rows: not stated
        run(su, f"UPDATE {table} SET tax_rate_pct = 18 WHERE id = :id", id=ids[table])
        assert str(rate(su, table, ids[table])) == "18.0000"
        run(su, f"UPDATE {table} SET tax_rate_pct = 0 WHERE id = :id", id=ids[table])
        for bad in ("-1", "100.5"):
            with pytest.raises(DBAPIError):
                run(
                    su,
                    f"UPDATE {table} SET tax_rate_pct = CAST(:v AS numeric) WHERE id = :id",
                    v=bad,
                    id=ids[table],
                )
        run(su, f"UPDATE {table} SET tax_rate_pct = 12.5 WHERE id = :id", id=ids[table])

    command.downgrade(cfg, PARENT)
    for table in TABLES:
        assert column(su, table) is None
        assert check_names(su, table) == set()
        assert run(su, f"SELECT count(*) FROM {table} WHERE id = :id", id=ids[table]) == [(1,)]

    command.upgrade(cfg, REVISION)
    for table in TABLES:
        assert column(su, table) == ("numeric", 7, 4, True)
        assert rate(su, table, ids[table]) is None
