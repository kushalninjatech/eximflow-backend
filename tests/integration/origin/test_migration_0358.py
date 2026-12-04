"""Migration 0358: `origin_worksheets` arrives with forced RLS and the tenant policy and the
constraints that keep prices, HS codes, validity and confirmation honest; the downgrade removes it
and the upgrade brings it back."""

from __future__ import annotations

import asyncio
import uuid
from typing import Any

from alembic import command
from alembic.config import Config
from alembic.script import ScriptDirectory
from pydantic import SecretStr
from sqlalchemy import text
from sqlalchemy.ext.asyncio import create_async_engine

from tests.integration.test_migrations import ROOT, empty_db

__all__ = ["empty_db"]

SCRIPT = ScriptDirectory.from_config(Config(str(ROOT / "alembic.ini")))
PARENT = SCRIPT.get_revision("0358").down_revision
TABLE = "origin_worksheets"


async def _run(dsn: str, sql: str) -> list[Any]:
    engine = create_async_engine(dsn)
    try:
        async with engine.begin() as conn:
            await conn.execute(text(f"SET LOCAL app.tenant_id = '{uuid.uuid4()}'"))
            result = await conn.execute(text(sql))
            return list(result.all()) if result.returns_rows else []
    finally:
        await engine.dispose()


def _rls(url: str) -> dict[str, tuple[bool, bool, bool]]:
    rows = asyncio.run(
        _run(
            url,
            "SELECT c.relname, c.relrowsecurity, c.relforcerowsecurity,"
            " EXISTS (SELECT 1 FROM pg_policies p WHERE p.tablename = c.relname"
            " AND p.policyname = 'tenant_isolation')"
            " FROM pg_class c JOIN pg_namespace n ON n.oid = c.relnamespace"
            " WHERE n.nspname = 'public' AND c.relkind = 'r'",
        )
    )
    return {str(r[0]): (bool(r[1]), bool(r[2]), bool(r[3])) for r in rows}


def test_migration_0358_upgrades_and_downgrades_cleanly(empty_db: Config) -> None:
    dsn = empty_db.attributes["dsn"]
    assert isinstance(dsn, SecretStr)
    url = dsn.get_secret_value()
    assert PARENT is not None
    command.upgrade(empty_db, PARENT)
    assert TABLE not in _rls(url)

    command.upgrade(empty_db, "0358")
    assert _rls(url)[TABLE] == (True, True, True)
    names = {
        str(r[0])
        for r in asyncio.run(
            _run(
                url,
                f"SELECT conname FROM pg_constraint WHERE conrelid = CAST('{TABLE}' AS regclass)",
            )
        )
    }
    assert {
        "pk_origin_worksheets",
        "ck_origin_worksheets_price_basis_valid",
        "ck_origin_worksheets_result_status_valid",
        "ck_origin_worksheets_currency_format",
        "ck_origin_worksheets_price_positive",
        "ck_origin_worksheets_hs_code_digits",
        "ck_origin_worksheets_inputs_array",
        "ck_origin_worksheets_validity_order",
        "ck_origin_worksheets_confirmed_has_decider",
        "ck_origin_worksheets_confirmed_passes",
        "fk_origin_worksheets_product_id_products",
        "fk_origin_worksheets_supersedes_id_origin_worksheets",
    } <= names

    command.downgrade(empty_db, PARENT)
    assert TABLE not in _rls(url)

    command.upgrade(empty_db, "head")
    assert TABLE in _rls(url)
