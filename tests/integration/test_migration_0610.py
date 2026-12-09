"""Migration 0610 (#617, ADR 0146): the API key request-log outcome CHECK widens from its live
values to `entity_forbidden`; the downgrade refuses while a row records it, then removes exactly
that value (values other migrations added stay). Runs on its own fresh database."""

from __future__ import annotations

import asyncio
import re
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
_SCRIPT = ScriptDirectory(str(ROOT / "alembic")).get_revision("0610")
assert _SCRIPT is not None
PARENT = str(_SCRIPT.down_revision)
TENANT = uuid.UUID("01890000-0000-7000-8000-0000000610aa")
VALUE = "entity_forbidden"
OTHER = "some_other_branch"
CHECK = "ck_api_key_requests_outcome_valid"


async def _run(dsn: str, sql: str, params: dict[str, Any]) -> list[Any]:
    engine = create_async_engine(dsn)
    try:
        async with engine.begin() as conn:
            await conn.execute(text(f"SET LOCAL app.tenant_id = '{TENANT}'"))
            result = await conn.execute(text(sql), params)
            return list(result.all()) if result.returns_rows else []
    finally:
        await engine.dispose()


def run(dsn: str, sql: str, **params: Any) -> list[Any]:
    return asyncio.run(_run(dsn, sql, params))


def _owner(cfg: Config) -> str:
    dsn = cfg.attributes["dsn"]
    assert isinstance(dsn, SecretStr)
    return dsn.get_secret_value()


def _values(dsn: str) -> set[str]:
    [(definition,)] = run(
        dsn,
        "SELECT pg_get_constraintdef(oid) FROM pg_constraint"
        " WHERE conname = :name AND conrelid = CAST('api_key_requests' AS regclass)",
        name=CHECK,
    )
    return set(re.findall(r"'([^']+)'", str(definition)))


def _widen(dsn: str, extra: str) -> None:
    """What another branch from the same parent does: add its own value."""
    allowed = ", ".join(f"'{v}'" for v in sorted(_values(dsn) | {extra}))
    run(dsn, f"ALTER TABLE api_key_requests DROP CONSTRAINT {CHECK}")
    run(dsn, f"ALTER TABLE api_key_requests ADD CONSTRAINT {CHECK} CHECK (outcome IN ({allowed}))")


def _key(dsn: str) -> uuid.UUID:
    """A synthetic workspace, its owner and one API key."""
    user, membership, key = uuid.uuid4(), uuid.uuid4(), uuid.uuid4()
    run(
        dsn,
        "INSERT INTO tenants (id, name, slug, status, home_cell, country, base_currency,"
        " timezone, locale, fiscal_year_start_month, trade_roles, signatories) VALUES"
        " (:t, 'syn-ae', 'syn-ae-0610', 'active', 'it-1', 'AE', 'AED', 'UTC', 'en', 1,"
        " ARRAY['trader'], CAST('[]' AS jsonb))",
        t=TENANT,
    )
    run(
        dsn,
        "INSERT INTO users (id, email, full_name, is_active) VALUES (:u, :e, 'Synthetic', true)",
        u=user,
        e=f"owner-{user.hex[:8]}@example.test",
    )
    run(
        dsn,
        "INSERT INTO memberships (id, tenant_id, user_id, role, status)"
        " VALUES (:id, :t, :u, 'owner', 'active')",
        id=membership,
        t=TENANT,
        u=user,
    )
    run(
        dsn,
        "INSERT INTO api_keys (id, tenant_id, name, key_id, secret_hash, member_id, scopes,"
        " status, ip_allowlist, version) VALUES (:id, :t, 'ERP sync', 'k0610abcdef', :h, :m,"
        " ARRAY['shipments:read'], 'active', ARRAY[]::varchar[], 1)",
        id=key,
        t=TENANT,
        h="0" * 64,
        m=membership,
    )
    return key


def _log(dsn: str, key: uuid.UUID, outcome: str) -> None:
    run(
        dsn,
        "INSERT INTO api_key_requests (id, tenant_id, api_key_id, created_at, method, path,"
        " outcome) VALUES (gen_random_uuid(), :t, :k, now(), 'GET', '/api/v1/shipments', :o)",
        t=TENANT,
        k=key,
        o=outcome,
    )


def test_round_trip_keeps_other_values_and_refuses_while_the_outcome_is_used(
    empty_db: Config,
) -> None:
    dsn = _owner(empty_db)
    command.upgrade(empty_db, PARENT)
    _widen(dsn, OTHER)
    before = _values(dsn)
    assert OTHER in before
    assert VALUE not in before
    key = _key(dsn)
    with pytest.raises(DBAPIError):
        _log(dsn, key, VALUE)

    command.upgrade(empty_db, "0610")
    assert _values(dsn) == before | {VALUE}
    _log(dsn, key, VALUE)
    _log(dsn, key, "allowed")

    with pytest.raises(RuntimeError, match="can't be downgraded"):
        command.downgrade(empty_db, PARENT)
    assert VALUE in _values(dsn)

    run(dsn, "DELETE FROM api_key_requests WHERE outcome = :o", o=VALUE)
    command.downgrade(empty_db, PARENT)
    assert _values(dsn) == before
    assert [r[0] for r in run(dsn, "SELECT outcome FROM api_key_requests")] == ["allowed"]

    command.upgrade(empty_db, "0610")
    assert _values(dsn) == before | {VALUE}
