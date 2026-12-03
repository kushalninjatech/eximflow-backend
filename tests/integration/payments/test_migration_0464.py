"""Migration 0464 (ADR 0375): the three realisation-request tables arrive with forced RLS and the
tenant policy, their CHECKs hold, a request gets a legal entity (ADR 0130), and the downgrade
removes exactly them."""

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
from sqlalchemy.exc import IntegrityError
from sqlalchemy.ext.asyncio import create_async_engine

from tests.integration.test_migrations import ROOT, empty_db

__all__ = ["empty_db"]

SCRIPT = ScriptDirectory.from_config(Config(str(ROOT / "alembic.ini")))
PARENT = SCRIPT.get_revision("0464").down_revision
NEW_TABLES = {"realisation_requests", "realisation_request_invoices", "realisation_request_links"}


async def _run(dsn: str, sql: str, tenant: uuid.UUID | None = None) -> list[Any]:
    engine = create_async_engine(dsn)
    try:
        async with engine.begin() as conn:
            await conn.execute(text(f"SET LOCAL app.tenant_id = '{tenant or uuid.uuid4()}'"))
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


def _insert(url: str, tenant: uuid.UUID, **cols: str) -> None:
    values = {
        "id": f"'{uuid.uuid4()}'",
        "tenant_id": f"'{tenant}'",
        "ref": f"'RRQ/26-27/{uuid.uuid4().hex[:4]}'",
        "kind": "'extension'",
        "status": "'draft'",
        "pack_code": "'IN'",
        "reason": "'synthetic'",
        "requested_date": "'2027-12-31'",
        "version": "1",
        **cols,
    }
    names = ", ".join(values)
    asyncio.run(
        _run(
            url,
            f"INSERT INTO realisation_requests ({names}) VALUES ({', '.join(values.values())})",
            tenant,
        )
    )


def test_migration_0464_upgrades_and_downgrades_cleanly(empty_db: Config) -> None:
    dsn = empty_db.attributes["dsn"]
    assert isinstance(dsn, SecretStr)
    url = dsn.get_secret_value()
    assert PARENT == "0301"
    command.upgrade(empty_db, PARENT)
    before = _rls(url)
    assert not NEW_TABLES & set(before)

    command.upgrade(empty_db, "0464")
    rls = _rls(url)
    for table in NEW_TABLES:
        assert rls[table] == (True, True, True), table
    assert set(rls) - set(before) == NEW_TABLES

    tenant = uuid.uuid4()
    asyncio.run(
        _run(
            url,
            "INSERT INTO tenants (id, name, slug, status, home_cell, country, base_currency, "
            "timezone, locale, fiscal_year_start_month, trade_roles, signatories) VALUES "
            f"('{tenant}', 'syn-in', 'syn-in-{tenant.hex[:8]}', 'active', 'it-1', 'IN', 'INR', "
            "'Asia/Kolkata', 'en', 4, ARRAY['exporter'], '[]'::jsonb)",
            tenant,
        )
    )
    _insert(url, tenant)
    # A request without an entity gets the workspace's default one (ADR 0130 trigger).
    [(entity_ok,)] = asyncio.run(
        _run(
            url,
            "SELECT bool_and(r.entity_id = le.id) FROM realisation_requests r "
            "JOIN legal_entities le ON le.tenant_id = r.tenant_id AND le.is_default",
            tenant,
        )
    )
    assert entity_ok is True
    # An extension needs its date; an amount request its amount; an approval its reference.
    bad: list[dict[str, str]] = [
        {"requested_date": "NULL"},
        {"kind": "'write_off'"},
        {"kind": "'write_off'", "requested_date": "NULL", "amount": "0"},
        {"status": "'approved'", "decided_on": "'2026-12-01'"},
        {"status": "'rejected'"},
        {"status": "'gone'"},
        {"kind": "'gift'"},
        {"currency": "'usd'"},
        {"extended_deadline": "'2027-12-31'"},
    ]
    for cols in bad:
        with pytest.raises(IntegrityError):
            _insert(url, tenant, **cols)
    _insert(
        url,
        tenant,
        kind="'write_off'",
        requested_date="NULL",
        amount="10.5",
        currency="'USD'",
        status="'approved'",
        decided_on="'2026-12-01'",
        bank_reference="'ADB-1'",
    )
    # Another tenant sees nothing.
    seen = asyncio.run(_run(url, "SELECT count(*) FROM realisation_requests", uuid.uuid4()))
    assert seen[0][0] == 0
    mine = asyncio.run(_run(url, "SELECT count(*) FROM realisation_requests", tenant))
    assert mine[0][0] == 2

    command.downgrade(empty_db, PARENT)
    assert set(_rls(url)) == set(before)

    command.upgrade(empty_db, "head")
    assert set(_rls(url)) >= NEW_TABLES
