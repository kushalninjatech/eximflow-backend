"""Migration 0520 (outside people): upgrades and downgrades cleanly, keeps both tables under forced
row-level security, and its indexes allow one live row per address and one per Clerk user in a
tenant."""

from __future__ import annotations

import asyncio
import uuid
from datetime import UTC, datetime
from typing import Any

import pytest
from alembic import command
from alembic.config import Config
from pydantic import SecretStr
from sqlalchemy import text
from sqlalchemy.exc import IntegrityError
from sqlalchemy.ext.asyncio import create_async_engine

from tests.integration.test_migrations import empty_db

__all__ = ["empty_db"]

PARENT = "0433"
TABLES = ("external_users", "external_access_grants")
PARTY = (
    "INSERT INTO parties (id, tenant_id, legal_name, roles, country, tax_ids, email_domains,"
    " is_active, version) VALUES (:id, :tid, 'Harbourline CHA Synthetic',"
    " ARRAY['customs_broker'], 'IN', '[]'::jsonb, ARRAY[]::varchar[], true, 1)"
)
USER = (
    "INSERT INTO external_users (id, tenant_id, party_id, email, name, kind, access_mode,"
    " auth_subject, archived_at, version)"
    " VALUES (:id, :tid, :party, :email, 'Ravi Synthetic', :kind, 'selected', :subject,"
    " :archived_at, 1)"
)


async def _run(dsn: str, tenant: uuid.UUID | None, sql: str, **params: Any) -> list[Any]:
    engine = create_async_engine(dsn)
    try:
        async with engine.begin() as conn:
            await conn.execute(text(f"SET LOCAL app.tenant_id = '{tenant or uuid.uuid4()}'"))
            result = await conn.execute(text(sql), params)
            return list(result.all()) if result.returns_rows else []
    finally:
        await engine.dispose()


def _q(url: str, sql: str, tenant: uuid.UUID | None = None, **params: Any) -> list[Any]:
    return asyncio.run(_run(url, tenant, sql, **params))


def _user(
    url: str,
    tenant: uuid.UUID,
    party: uuid.UUID,
    email: str,
    *,
    kind: str = "cha",
    subject: str | None = None,
    archived: bool = False,
) -> uuid.UUID:
    new = uuid.uuid4()
    _q(
        url,
        USER,
        tenant,
        id=new,
        tid=tenant,
        party=party,
        email=email,
        kind=kind,
        subject=subject,
        archived_at=datetime(2026, 12, 1, tzinfo=UTC) if archived else None,
    )
    return new


def test_migration_0520_round_trip(empty_db: Config) -> None:
    dsn = empty_db.attributes["dsn"]
    assert isinstance(dsn, SecretStr)
    url = dsn.get_secret_value()
    exists = "SELECT to_regclass('public.external_users') IS NOT NULL"

    command.upgrade(empty_db, PARENT)
    assert _q(url, exists) == [(False,)]
    command.upgrade(empty_db, "0520")
    assert _q(url, exists) == [(True,)]

    for table in TABLES:
        [(enabled, forced)] = _q(
            url,
            "SELECT relrowsecurity, relforcerowsecurity FROM pg_class WHERE relname = :t",
            t=table,
        )
        assert (enabled, forced) == (True, True), table
        assert _q(url, "SELECT policyname FROM pg_policies WHERE tablename = :t", t=table) == [
            ("tenant_isolation",)
        ]
        assert _q(
            url,
            "SELECT has_table_privilege('eximflow_app', :t, 'SELECT, INSERT, UPDATE, DELETE')",
            t=table,
        ) == [(True,)]

    columns = {
        r[0]: (r[1], r[2])
        for r in _q(
            url,
            "SELECT column_name, data_type, is_nullable FROM information_schema.columns"
            " WHERE table_name = 'external_users'",
        )
    }
    assert columns["status"] == ("character varying", "NO")
    assert columns["auth_subject"] == ("character varying", "YES")
    assert columns["invite_expires_at"] == ("timestamp with time zone", "YES")
    assert {
        "language",
        "access_mode",
        "invitation_external_id",
        "invited_by",
        "last_seen_at",
    } <= set(columns)

    a, b = uuid.uuid4(), uuid.uuid4()
    party_a, party_b = uuid.uuid4(), uuid.uuid4()
    _q(url, PARTY, a, id=party_a, tid=a)
    _q(url, PARTY, b, id=party_b, tid=b)
    first = _user(url, a, party_a, "ops@harbourline-cha.example", subject="user_1")
    [(status, language)] = _q(
        url, "SELECT status, language FROM external_users WHERE id = :i", a, i=first
    )
    assert (status, language) == ("invited", "en")

    # One live row per lower(email) in a tenant; archived rows and other tenants don't count.
    with pytest.raises(IntegrityError):
        _user(url, a, party_a, "OPS@harbourline-cha.example")
    _user(url, a, party_a, "ops@harbourline-cha.example", archived=True)
    _user(url, b, party_b, "ops@harbourline-cha.example", subject="user_1")
    # One row per Clerk user in a tenant.
    with pytest.raises(IntegrityError):
        _user(url, a, party_a, "other@harbourline-cha.example", subject="user_1")
    # The CHECKs mirror the StrEnums.
    with pytest.raises(IntegrityError):
        _user(url, a, party_a, "x@harbourline-cha.example", kind="carrier")

    # Grants: unique per (person, subject); the subject type is checked.
    grant = (
        "INSERT INTO external_access_grants (id, tenant_id, external_user_id, subject_type,"
        " subject_id) VALUES (:id, :tid, :u, :st, :sid)"
    )
    shipment = uuid.uuid4()
    _q(url, grant, a, id=uuid.uuid4(), tid=a, u=first, st="shipment", sid=shipment)
    with pytest.raises(IntegrityError):
        _q(url, grant, a, id=uuid.uuid4(), tid=a, u=first, st="shipment", sid=shipment)
    with pytest.raises(IntegrityError):
        _q(url, grant, a, id=uuid.uuid4(), tid=a, u=first, st="invoice", sid=uuid.uuid4())
    # Another tenant sees nothing and can't write for this one.
    assert _q(url, "SELECT count(*) FROM external_access_grants", b) == [(0,)]
    with pytest.raises(Exception, match="row-level security"):
        _q(url, grant, b, id=uuid.uuid4(), tid=a, u=first, st="shipment", sid=uuid.uuid4())

    command.downgrade(empty_db, PARENT)
    assert _q(url, exists) == [(False,)]
    assert _q(url, "SELECT to_regclass('public.external_access_grants') IS NOT NULL") == [(False,)]
    command.upgrade(empty_db, "head")
    assert _q(url, exists) == [(True,)]
