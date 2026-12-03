"""AC8: migration 0352 (ADR 0281) adds the invoice tax-treatment and e-invoice columns with the
scheme-with-reference CHECK, and its downgrade removes exactly them."""

from __future__ import annotations

import asyncio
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
PARENT = SCRIPT.get_revision("0352").down_revision
COLUMNS = {
    "tax_treatment_code": ("character varying", 48),
    "tax_treatment": ("jsonb", None),
    "e_invoice_scheme": ("character varying", 32),
    "e_invoice_reference": ("character varying", 128),
    "e_invoice_qr": ("text", None),
    "e_invoice_recorded_at": ("timestamp with time zone", None),
}
CHECK = "ck_invoices_e_invoice_scheme_with_reference"


async def _run(dsn: str, sql: str) -> list[Any]:
    engine = create_async_engine(dsn)
    try:
        async with engine.begin() as conn:
            result = await conn.execute(text(sql))
            return list(result.all()) if result.returns_rows else []
    finally:
        await engine.dispose()


def _columns(url: str) -> dict[str, tuple[str, int | None, str]]:
    found = asyncio.run(
        _run(
            url,
            "SELECT column_name, data_type, character_maximum_length, is_nullable"
            " FROM information_schema.columns WHERE table_name = 'invoices'",
        )
    )
    return {str(r[0]): (str(r[1]), r[2], str(r[3])) for r in found}


def _checks(url: str) -> dict[str, str]:
    found = asyncio.run(
        _run(
            url,
            "SELECT conname, pg_get_constraintdef(oid) FROM pg_constraint"
            " WHERE conrelid = CAST('invoices' AS regclass) AND contype = 'c'",
        )
    )
    return {str(r[0]): str(r[1]) for r in found}


def test_ac8_migration(empty_db: Config) -> None:
    dsn = empty_db.attributes["dsn"]
    assert isinstance(dsn, SecretStr)
    url = dsn.get_secret_value()
    assert PARENT is not None
    command.upgrade(empty_db, PARENT)
    before = _columns(url)
    assert not set(COLUMNS) & set(before)
    assert CHECK not in _checks(url)

    command.upgrade(empty_db, "0352")
    after = _columns(url)
    for name, (kind, length) in COLUMNS.items():
        assert after[name] == (kind, length, "YES"), name
    definition = _checks(url)[CHECK]
    assert "e_invoice_reference IS NULL" in definition
    assert "e_invoice_scheme IS NULL" in definition

    command.downgrade(empty_db, PARENT)
    assert _columns(url) == before
    assert CHECK not in _checks(url)

    command.upgrade(empty_db, "head")
    assert set(COLUMNS) <= set(_columns(url))
