"""Migration 0748 (#675, ADR 0733): GUID columns on the Tally masters and party links, the stock
item links and the master review list under forced RLS; the downgrade drops what it added and
keeps the rows that were there before. Runs on its own fresh database. Synthetic data only."""

from __future__ import annotations

import asyncio
import uuid
from datetime import UTC, datetime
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

# The migration's parent, read from the script so the test follows a re-chain at merge.
_SCRIPT = ScriptDirectory(str(ROOT / "alembic")).get_revision("0748")
assert _SCRIPT is not None
PARENT = str(_SCRIPT.down_revision)
TENANT_A = uuid.UUID("01890000-0000-7000-8000-0000000748aa")
TENANT_B = uuid.UUID("01890000-0000-7000-8000-0000000748bb")
NEW_TABLES = ("tally_stock_item_links", "tally_master_reviews")


async def _run(dsn: str, sql: str, tenant: uuid.UUID | None, params: dict[str, Any]) -> list[Any]:
    engine = create_async_engine(dsn)
    try:
        async with engine.begin() as conn:
            if tenant is not None:
                await conn.execute(text(f"SET LOCAL app.tenant_id = '{tenant}'"))
            result = await conn.execute(text(sql), params)
            return list(result.all()) if result.returns_rows else []
    finally:
        await engine.dispose()


def run(dsn: str, sql: str, tenant: uuid.UUID | None = TENANT_A, **params: Any) -> list[Any]:
    return asyncio.run(_run(dsn, sql, tenant, params))


def _owner(cfg: Config) -> str:
    dsn = cfg.attributes["dsn"]
    assert isinstance(dsn, SecretStr)
    return dsn.get_secret_value()


def _app(owner: str) -> str:
    return owner.replace("eximflow_owner:eximflow_owner@", "eximflow_app:eximflow_app@", 1)


def _columns(dsn: str, table: str) -> set[str]:
    rows = run(
        dsn,
        "SELECT column_name FROM information_schema.columns WHERE table_name = :t",
        None,
        t=table,
    )
    return {r[0] for r in rows}


def _tables(dsn: str) -> set[str]:
    rows = run(
        dsn,
        "SELECT tablename FROM pg_tables WHERE tablename = ANY(:names)",
        None,
        names=list(NEW_TABLES),
    )
    return {r[0] for r in rows}


def _rls(dsn: str, table: str) -> tuple[bool, bool]:
    [(enabled, forced)] = run(
        dsn,
        "SELECT relrowsecurity, relforcerowsecurity FROM pg_class WHERE relname = :t",
        None,
        t=table,
    )
    return bool(enabled), bool(forced)


def _tenant(dsn: str, tenant: uuid.UUID, slug: str) -> None:
    run(
        dsn,
        "INSERT INTO tenants (id, name, slug, status, home_cell, country, base_currency,"
        " timezone, locale, fiscal_year_start_month, trade_roles, signatories) VALUES"
        " (:t, 'syn-in', :slug, 'active', 'it-1', 'IN', 'INR', 'UTC', 'en', 4,"
        " ARRAY['trader'], CAST('[]' AS jsonb))",
        tenant,
        t=tenant,
        slug=slug,
    )


def _party(dsn: str, tenant: uuid.UUID) -> uuid.UUID:
    pid = uuid.uuid4()
    run(
        dsn,
        "INSERT INTO parties (id, tenant_id, legal_name, roles, country, tax_ids, email_domains,"
        " is_active, version) VALUES (:id, :t, 'Synthetic Buyer Ltd', ARRAY['customer'], 'IN',"
        " CAST('[]' AS jsonb), ARRAY[]::varchar[], true, 1)",
        tenant,
        id=pid,
        t=tenant,
    )
    return pid


def _product(dsn: str, tenant: uuid.UUID) -> uuid.UUID:
    pid = uuid.uuid4()
    run(
        dsn,
        "INSERT INTO products (id, tenant_id, sku, name, category, unit, is_dg, attributes,"
        " version) VALUES (:id, :t, :sku, 'Canvas 10 oz', 'other', 'MTR', false,"
        " CAST('{}' AS jsonb), 1)",
        tenant,
        id=pid,
        t=tenant,
        sku=f"CNV-{pid.hex[:6]}",
    )
    return pid


def _review(dsn: str, tenant: uuid.UUID, **overrides: Any) -> None:
    values: dict[str, Any] = {
        "kind": "ledger",
        "reason": "ambiguous",
        "name": "Patel Traders",
        "status": "open",
        "resolved": None,
    } | overrides
    run(
        dsn,
        "INSERT INTO tally_master_reviews (id, tenant_id, kind, reason, tally_name, candidates,"
        " status, resolved_at) VALUES (gen_random_uuid(), :t, :kind, :reason, :name,"
        " CAST('[]' AS jsonb), :status, :resolved)",
        tenant,
        t=tenant,
        **values,
    )


def _count(dsn: str, table: str, tenant: uuid.UUID | None) -> int:
    [(n,)] = run(dsn, f"SELECT count(*) FROM {table}", tenant)
    return int(n)


def test_round_trip(empty_db: Config) -> None:
    dsn = _owner(empty_db)
    command.upgrade(empty_db, PARENT)
    assert not _tables(dsn)
    assert "guid" not in _columns(dsn, "tally_masters")
    _tenant(dsn, TENANT_A, "syn-in-0748a")
    _tenant(dsn, TENANT_B, "syn-in-0748b")
    party = _party(dsn, TENANT_A)
    product = _product(dsn, TENANT_A)
    run(
        dsn,
        "INSERT INTO tally_masters (id, tenant_id, kind, name, parent, synced_at) VALUES"
        " (gen_random_uuid(), :t, 'ledger', 'Old Ledger', 'Sundry Debtors', now())",
        t=TENANT_A,
    )
    run(
        dsn,
        "INSERT INTO tally_party_ledgers (id, tenant_id, party_id, ledger_name, created_by_sync,"
        " synced_version) VALUES (gen_random_uuid(), :t, :p, 'Old Ledger', true, 1)",
        t=TENANT_A,
        p=party,
    )

    command.upgrade(empty_db, "0748")
    assert _tables(dsn) == set(NEW_TABLES)
    assert {"guid"} <= _columns(dsn, "tally_masters")
    assert {"tally_guid"} <= _columns(dsn, "tally_party_ledgers")
    # Rows from before keep working: the GUID is simply not known yet.
    assert run(dsn, "SELECT guid FROM tally_masters") == [(None,)]
    assert run(dsn, "SELECT tally_guid FROM tally_party_ledgers") == [(None,)]
    for table in NEW_TABLES:
        assert _rls(dsn, table) == (True, True)

    run(
        dsn,
        "INSERT INTO tally_stock_item_links (id, tenant_id, product_id, stock_item_name,"
        " matched_by) VALUES (gen_random_uuid(), :t, :p, 'Canvas 10 oz', 'auto')",
        t=TENANT_A,
        p=product,
    )
    with pytest.raises(DBAPIError):  # one stock item link per product
        run(
            dsn,
            "INSERT INTO tally_stock_item_links (id, tenant_id, product_id, stock_item_name,"
            " matched_by) VALUES (gen_random_uuid(), :t, :p, 'Canvas', 'person')",
            t=TENANT_A,
            p=product,
        )
    with pytest.raises(DBAPIError):  # matched_by is auto or person
        run(
            dsn,
            "INSERT INTO tally_stock_item_links (id, tenant_id, product_id, stock_item_name,"
            " matched_by) VALUES (gen_random_uuid(), :t, :p, 'X', 'robot')",
            t=TENANT_A,
            p=_product(dsn, TENANT_A),
        )

    _review(dsn, TENANT_A)
    with pytest.raises(DBAPIError):  # one open row per kind, reason and name
        _review(dsn, TENANT_A)
    # Closed rows are not held to it, and the same name in another workspace is free.
    _review(dsn, TENANT_A, status="ignored", resolved=datetime(2026, 12, 10, tzinfo=UTC))
    _review(dsn, TENANT_B)
    with pytest.raises(DBAPIError):  # only ledgers and stock items
        _review(dsn, TENANT_A, kind="group", name="G")
    with pytest.raises(DBAPIError):  # open rows have no resolution time...
        _review(dsn, TENANT_A, name="N1", resolved=datetime(2026, 12, 10, tzinfo=UTC))
    with pytest.raises(DBAPIError):  # ...closed rows have one
        _review(dsn, TENANT_A, name="N2", status="linked")
    with pytest.raises(DBAPIError):
        _review(dsn, TENANT_A, name="N3", reason="vanished")

    # Row-level security as the app role: each workspace sees its own rows, none without one.
    app = _app(dsn)
    assert _count(app, "tally_master_reviews", TENANT_A) == 2
    assert _count(app, "tally_master_reviews", TENANT_B) == 1
    assert _count(app, "tally_master_reviews", None) == 0
    assert _count(app, "tally_stock_item_links", TENANT_B) == 0

    command.downgrade(empty_db, PARENT)
    assert not _tables(dsn)
    assert "guid" not in _columns(dsn, "tally_masters")
    assert "tally_guid" not in _columns(dsn, "tally_party_ledgers")
    assert run(dsn, "SELECT name FROM tally_masters") == [("Old Ledger",)]
    assert run(dsn, "SELECT ledger_name FROM tally_party_ledgers") == [("Old Ledger",)]

    command.upgrade(empty_db, "0748")
    assert _tables(dsn) == set(NEW_TABLES)
