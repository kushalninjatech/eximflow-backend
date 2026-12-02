"""Migration 0059 composes with other branches: the import kinds and the track-history sources are
added to what the live CHECKs allow (a value another branch added from the same parent survives),
the opening columns default to zero, and a downgrade removes exactly its own values, deleting the
imports of its kinds."""

from __future__ import annotations

import asyncio
import re
import uuid
from typing import Any

from alembic import command
from alembic.config import Config
from pydantic import SecretStr
from sqlalchemy import text
from sqlalchemy.ext.asyncio import create_async_engine

from tests.integration.test_migrations import empty_db

__all__ = ["empty_db"]

PARENT = "0072"
KINDS = {
    "price_lists",
    "open_orders",
    "open_shipments",
    "open_invoices",
    "open_realisations",
    "open_lcs",
}
TENANT = uuid.uuid4()


async def _run(dsn: str, sql: str, **params: Any) -> list[Any]:
    engine = create_async_engine(dsn)
    try:
        async with engine.begin() as conn:
            await conn.execute(text(f"SET LOCAL app.tenant_id = '{TENANT}'"))
            result = await conn.execute(text(sql), params)
            return list(result.all()) if result.returns_rows else []
    finally:
        await engine.dispose()


def _values(url: str, table: str, column: str) -> set[str]:
    [(definition,)] = asyncio.run(
        _run(
            url,
            "SELECT pg_get_constraintdef(oid) FROM pg_constraint"
            " WHERE conname = :n AND conrelid = CAST(:t AS regclass)",
            n=f"ck_{table}_{column}_valid",
            t=table,
        )
    )
    return set(re.findall(r"'([^']+)'", str(definition)))


def _extend(url: str, table: str, column: str, extra: str) -> None:
    values = sorted(_values(url, table, column) | {extra})
    allowed = ", ".join(f"'{v}'" for v in values)
    name = f"ck_{table}_{column}_valid"
    asyncio.run(_run(url, f"ALTER TABLE {table} DROP CONSTRAINT {name}"))
    asyncio.run(
        _run(url, f"ALTER TABLE {table} ADD CONSTRAINT {name} CHECK ({column} IN ({allowed}))")
    )


def _insert_import(url: str, kind: str) -> None:
    asyncio.run(
        _run(
            url,
            "INSERT INTO imports (id, tenant_id, kind, status, filename, file_key, file_sha256,"
            " size_bytes, row_count, headers, proposal, summary)"
            " VALUES (:id, :tenant, :kind, 'validated', 'f.csv', 'k', 'x', 1, 1, '[]', '[]', '{}')",
            id=uuid.uuid4(),
            tenant=TENANT,
            kind=kind,
        )
    )


def _kinds_in_use(url: str) -> set[str]:
    return {r[0] for r in asyncio.run(_run(url, "SELECT kind FROM imports"))}


def test_checks_extend_the_live_values_and_the_downgrade_removes_only_ours(
    empty_db: Config,
) -> None:
    dsn = empty_db.attributes["dsn"]
    assert isinstance(dsn, SecretStr)
    url = dsn.get_secret_value()
    command.upgrade(empty_db, PARENT)
    # Another branch added its own values from the same parent.
    _extend(url, "imports", "kind", "tally_masters")
    _extend(url, "shipment_track_changes", "source", "tracking")
    kinds_before = _values(url, "imports", "kind")
    sources_before = _values(url, "shipment_track_changes", "source")

    command.upgrade(empty_db, "0059")
    assert _values(url, "imports", "kind") == kinds_before | KINDS
    assert _values(url, "shipment_track_changes", "source") == sources_before | {"opening_balance"}
    assert _values(url, "imported_records", "subject_type") == {
        "price_list",
        "sales_order",
        "shipment",
        "invoice",
        "realisation_record",
        "letter_of_credit",
    }
    [(drawn, settled)] = asyncio.run(
        _run(
            url,
            "SELECT column_default, is_nullable FROM information_schema.columns"
            " WHERE table_name = 'letters_of_credit' AND column_name = 'opening_drawn_amount'",
        )
    )
    assert "0" in str(drawn)
    assert settled == "NO"
    [(nullable,)] = asyncio.run(
        _run(
            url,
            "SELECT is_nullable FROM information_schema.columns"
            " WHERE table_name = 'realisation_records' AND column_name = 'payment_id'",
        )
    )
    assert nullable == "YES"
    _insert_import(url, "open_realisations")
    _insert_import(url, "tally_masters")
    assert _kinds_in_use(url) == {"open_realisations", "tally_masters"}

    command.downgrade(empty_db, PARENT)
    assert _values(url, "imports", "kind") == kinds_before
    assert _values(url, "shipment_track_changes", "source") == sources_before
    # The imports of our kinds went with them; the other branch's stayed.
    assert _kinds_in_use(url) == {"tally_masters"}
    command.upgrade(empty_db, "head")
