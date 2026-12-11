"""Migration 0820 (#739): `origin_worksheets` gains nullable `exporting_country` and
`importing_country` with alpha-2 format CHECKs; existing rows read null; the downgrade drops the
CHECKs and columns and the upgrade restores them. Runs on its own fresh database (`empty_db`),
never the shared one."""

from __future__ import annotations

import asyncio
import uuid
from typing import Any

import pytest
from alembic import command
from alembic.config import Config
from alembic.script import ScriptDirectory
from pydantic import SecretStr
from sqlalchemy import text
from sqlalchemy.exc import DBAPIError
from sqlalchemy.ext.asyncio import create_async_engine

from tests.integration.test_migrations import ROOT, empty_db

__all__ = ["empty_db"]

_SCRIPT = ScriptDirectory.from_config(Config(str(ROOT / "alembic.ini"))).get_revision("0820")
assert _SCRIPT is not None
PARENT = str(_SCRIPT.down_revision)
TABLE = "origin_worksheets"
COLUMNS = ("exporting_country", "importing_country")
CHECKS = {f"ck_{TABLE}_{c}_format" for c in COLUMNS}
TENANT = uuid.UUID("01890000-0000-7000-8000-000000082000")


async def _run(url: str, sql: str, params: dict[str, Any]) -> list[Any]:
    engine = create_async_engine(url)
    try:
        async with engine.begin() as conn:
            await conn.execute(text(f"SET LOCAL app.tenant_id = '{TENANT}'"))
            result = await conn.execute(text(sql), params)
            return list(result.all()) if result.returns_rows else []
    finally:
        await engine.dispose()


def run(url: str, sql: str, **params: Any) -> list[Any]:
    return asyncio.run(_run(url, sql, params))


def _url(cfg: Config) -> str:
    dsn = cfg.attributes["dsn"]
    assert isinstance(dsn, SecretStr)
    return dsn.get_secret_value()


def _columns(url: str) -> dict[str, tuple[str, str, int | None]]:
    rows = run(
        url,
        "SELECT column_name, data_type, is_nullable, character_maximum_length"
        " FROM information_schema.columns WHERE table_name = :t AND column_name = ANY(:c)",
        t=TABLE,
        c=list(COLUMNS),
    )
    return {str(r[0]): (str(r[1]), str(r[2]), r[3]) for r in rows}


def _checks(url: str) -> set[str]:
    rows = run(
        url,
        "SELECT conname FROM pg_constraint WHERE conrelid = CAST(:t AS regclass) AND contype = 'c'",
        t=TABLE,
    )
    return {str(r[0]) for r in rows} & CHECKS


def _worksheet(url: str, **extra: str) -> uuid.UUID:
    product = uuid.uuid4()
    run(
        url,
        "INSERT INTO products (id, tenant_id, sku, name, category, unit, is_dg, attributes,"
        " version) VALUES (:id, :t, :sku, :sku, 'other', 'KGM', false, '{}', 1)",
        id=product,
        t=TENANT,
        sku=f"MEOH-{uuid.uuid4().hex[:6]}",
    )
    sheet = uuid.uuid4()
    cols = "".join(f", {k}" for k in extra)
    vals = "".join(f", :{k}" for k in extra)
    run(
        url,
        "INSERT INTO origin_worksheets (id, tenant_id, product_id, agreement_code, hs_code,"
        " price_basis, price_amount, price_currency, result, result_status, valid_from,"
        f" revision_no, version{cols}) VALUES (:id, :t, :p, 'SYNTH-FTA', '29051100', 'EXW',"
        f" 100000, 'USD', '{{}}'::jsonb, 'pass', current_date, 1, 1{vals})",
        id=sheet,
        t=TENANT,
        p=product,
        **extra,
    )
    return sheet


def test_0820_adds_nullable_country_columns_with_checks(empty_db: Config) -> None:
    url = _url(empty_db)
    command.upgrade(empty_db, PARENT)
    assert _columns(url) == {}
    existing = _worksheet(url)

    command.upgrade(empty_db, "0820")
    assert _columns(url) == {c: ("character varying", "YES", 2) for c in COLUMNS}
    assert _checks(url) == CHECKS
    # A row from before the migration reads null in both.
    [(exporter, importer)] = run(
        url,
        "SELECT exporting_country, importing_country FROM origin_worksheets WHERE id = :id",
        id=existing,
    )
    assert (exporter, importer) == (None, None)
    _worksheet(url, exporting_country="IN", importing_country="DE")
    for column in COLUMNS:
        for bad in ("in", "I1"):
            with pytest.raises(DBAPIError, match=f"ck_{TABLE}_{column}_format"):
                _worksheet(url, **{column: bad})
        # Three letters don't fit the column at all.
        with pytest.raises(DBAPIError):
            _worksheet(url, **{column: "IND"})


def test_0820_round_trip(empty_db: Config) -> None:
    url = _url(empty_db)
    command.upgrade(empty_db, "0820")
    assert _checks(url) == CHECKS

    command.downgrade(empty_db, PARENT)
    assert _columns(url) == {}
    assert _checks(url) == set()

    command.upgrade(empty_db, "head")
    assert _columns(url) == {c: ("character varying", "YES", 2) for c in COLUMNS}
    assert _checks(url) == CHECKS
