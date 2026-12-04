"""Migration 0310 composes with other branches (the live-constraint rule): `access_request`
joins the notification kinds the database allows, a kind another branch added from the same
parent survives, and the downgrade removes exactly its own value and rows."""

from __future__ import annotations

import asyncio
import re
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

PARENT = (
    ScriptDirectory.from_config(Config(str(ROOT / "alembic.ini")))
    .get_revision("0310")
    .down_revision
)


async def _run(dsn: str, sql: str, tenant: uuid.UUID | None = None, **params: Any) -> list[Any]:
    engine = create_async_engine(dsn)
    try:
        async with engine.begin() as conn:
            await conn.execute(text(f"SET LOCAL app.tenant_id = '{tenant or uuid.uuid4()}'"))
            result = await conn.execute(text(sql), params)
            return list(result.all()) if result.returns_rows else []
    finally:
        await engine.dispose()


def _kinds(url: str) -> set[str]:
    [(definition,)] = asyncio.run(
        _run(
            url,
            "SELECT pg_get_constraintdef(oid) FROM pg_constraint"
            " WHERE conname = 'ck_notifications_kind_valid'"
            " AND conrelid = CAST('notifications' AS regclass)",
        )
    )
    return set(re.findall(r"'([^']+)'", str(definition)))


def test_ac6_migration_round_trip(empty_db: Config) -> None:
    dsn = empty_db.attributes["dsn"]
    assert isinstance(dsn, SecretStr)
    url = dsn.get_secret_value()
    command.upgrade(empty_db, PARENT)
    parent = _kinds(url)
    assert "access_request" not in parent
    # Another branch added a kind from the same parent.
    allowed = ", ".join(f"'{v}'" for v in sorted(parent | {"report_ready"}))
    asyncio.run(_run(url, "ALTER TABLE notifications DROP CONSTRAINT ck_notifications_kind_valid"))
    asyncio.run(
        _run(
            url,
            "ALTER TABLE notifications ADD CONSTRAINT ck_notifications_kind_valid"
            f" CHECK (kind IN ({allowed}))",
        )
    )
    before = _kinds(url)

    command.upgrade(empty_db, "0310")
    assert _kinds(url) == before | {"access_request"}

    # Existing rows: the downgrade removes the new kind's rows (through RLS) and keeps the rest.
    tenant, user = uuid.uuid4(), uuid.uuid4()
    asyncio.run(
        _run(
            url,
            "INSERT INTO tenants (id, name, slug, status, home_cell, country, base_currency, timezone, locale,"
            " fiscal_year_start_month, trade_roles)"
            " VALUES (:t, 'T', :slug, 'active', 'c1', 'IN', 'INR', 'UTC', 'en', 1, '{}')",
            tenant=tenant,
            t=tenant,
            slug=f"t-{tenant.hex[:12]}",
        )
    )
    asyncio.run(
        _run(
            url,
            "INSERT INTO users (id, email, full_name, is_active) VALUES (:u, :e, 'U', true)",
            tenant=tenant,
            u=user,
            e=f"{user.hex}@example.test",
        )
    )
    for kind in ("access_request", "report_ready"):
        asyncio.run(
            _run(
                url,
                "INSERT INTO notifications (id, tenant_id, recipient_id, kind, title, dedupe_key, in_app, emailed)"
                " VALUES (:i, :t, :u, :k, 'x', :d, true, false)",
                tenant=tenant,
                i=uuid.uuid4(),
                t=tenant,
                u=user,
                k=kind,
                d=f"{kind}:1",
            )
        )

    command.downgrade(empty_db, PARENT)
    assert _kinds(url) == before
    left = asyncio.run(_run(url, "SELECT kind FROM notifications", tenant=tenant))
    assert [r[0] for r in left] == ["report_ready"]
    command.upgrade(empty_db, "head")
    assert "access_request" in _kinds(url)
