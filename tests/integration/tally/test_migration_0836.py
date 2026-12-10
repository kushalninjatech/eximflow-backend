"""Migration 0836 (#654, ADR 0732): nine mapping columns on `tally_settings` and wider `kind` and
`source_type` CHECKs on `tally_sync_items`; the downgrade deletes the items of the new kinds and
sources, narrows the CHECKs and drops the columns. Runs on its own fresh database. Synthetic data
only."""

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

# The migration's parent, read from the script so the test follows a re-chain at merge.
_SCRIPT = ScriptDirectory(str(ROOT / "alembic")).get_revision("0836")
assert _SCRIPT is not None
PARENT = str(_SCRIPT.down_revision)
TENANT = uuid.UUID("01890000-0000-7000-8000-0000000836aa")
NULLABLE = {
    "purchase_ledger",
    "expense_ledger",
    "input_tax_ledger",
    "input_igst_ledger",
    "input_cgst_ledger",
    "input_sgst_ledger",
}
DEFAULTED = {
    "supplier_group": "Sundry Creditors",
    "purchase_voucher_type": "Purchase",
    "payment_voucher_type": "Payment",
}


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


def run(dsn: str, sql: str, tenant: uuid.UUID | None = TENANT, **params: Any) -> list[Any]:
    return asyncio.run(_run(dsn, sql, tenant, params))


def _owner(cfg: Config) -> str:
    dsn = cfg.attributes["dsn"]
    assert isinstance(dsn, SecretStr)
    return dsn.get_secret_value()


def _columns(dsn: str) -> set[str]:
    rows = run(
        dsn,
        "SELECT column_name FROM information_schema.columns WHERE table_name = 'tally_settings'",
        None,
    )
    return {r[0] for r in rows}


def _item(dsn: str, kind: str, source_type: str) -> None:
    run(
        dsn,
        "INSERT INTO tally_sync_items (id, tenant_id, kind, source_type, source_id, revision,"
        " idempotency_key, status, attempts, generation, next_attempt_at) VALUES"
        " (gen_random_uuid(), :t, :kind, :source, gen_random_uuid(), 1, :key, 'pending', 0, 0,"
        " now())",
        t=TENANT,
        kind=kind,
        source=source_type,
        key=f"k:{uuid.uuid4()}",
    )


def _kinds(dsn: str) -> list[str]:
    return sorted(r[0] for r in run(dsn, "SELECT kind FROM tally_sync_items ORDER BY kind"))


def test_round_trip_and_widened_checks(empty_db: Config) -> None:
    dsn = _owner(empty_db)
    command.upgrade(empty_db, PARENT)
    assert not (NULLABLE | set(DEFAULTED)) & _columns(dsn)
    run(
        dsn,
        "INSERT INTO tenants (id, name, slug, status, home_cell, country, base_currency,"
        " timezone, locale, fiscal_year_start_month, trade_roles, signatories) VALUES"
        " (:t, 'syn-in', 'syn-in-0836', 'active', 'it-1', 'IN', 'INR', 'UTC', 'en', 4,"
        " ARRAY['trader'], CAST('[]' AS jsonb))",
        t=TENANT,
    )
    run(
        dsn,
        "INSERT INTO tally_settings (id, tenant_id, enabled, bank_ledgers, sales_voucher_type,"
        " receipt_voucher_type, credit_note_voucher_type, debit_note_voucher_type,"
        " party_ledger_template, customer_group, party_ledgers, currency_mode, rate_source,"
        " rate_max_age_days, version) VALUES (gen_random_uuid(), :t, false, CAST('{}' AS jsonb),"
        " 'Sales', 'Receipt', 'Credit Note', 'Debit Note', '{legal_name}', 'Sundry Debtors',"
        " CAST('{}' AS jsonb), 'base', 'any', 31, 1)",
        t=TENANT,
    )
    _item(dsn, "sales_voucher", "invoice")
    with pytest.raises(DBAPIError):  # the new kinds are not allowed yet
        _item(dsn, "purchase_voucher", "invoice")

    command.upgrade(empty_db, "0836")
    assert (NULLABLE | set(DEFAULTED)) <= _columns(dsn)
    [row] = run(
        dsn,
        "SELECT supplier_group, purchase_voucher_type, payment_voucher_type FROM tally_settings",
    )
    assert tuple(row) == tuple(DEFAULTED.values())  # rows from before get the defaults
    assert run(dsn, "SELECT purchase_ledger, input_sgst_ledger FROM tally_settings") == [
        (None, None)
    ]
    _item(dsn, "purchase_voucher", "vendor_bill")
    _item(dsn, "payment_voucher", "outgoing_payment")
    with pytest.raises(DBAPIError):  # still a closed set
        _item(dsn, "bogus_voucher", "vendor_bill")
    with pytest.raises(DBAPIError):
        _item(dsn, "purchase_voucher", "bogus_source")
    assert _kinds(dsn) == ["payment_voucher", "purchase_voucher", "sales_voucher"]

    command.downgrade(empty_db, PARENT)
    assert not (NULLABLE | set(DEFAULTED)) & _columns(dsn)
    assert _kinds(dsn) == ["sales_voucher"]  # the rows of the new kinds went with them
    with pytest.raises(DBAPIError):
        _item(dsn, "payment_voucher", "outgoing_payment")
    with pytest.raises(DBAPIError):
        _item(dsn, "sales_voucher", "vendor_bill")

    command.upgrade(empty_db, "0836")
    assert (NULLABLE | set(DEFAULTED)) <= _columns(dsn)
    _item(dsn, "purchase_voucher", "vendor_bill")
