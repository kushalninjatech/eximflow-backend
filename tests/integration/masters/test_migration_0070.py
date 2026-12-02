"""Migration 0070 composes with other branches and keeps existing data: the notification-kind
CHECK is extended from what the database allows (a value another branch added survives), every
existing workspace gets a default entity from its profile and its records are backfilled to it,
and the downgrade removes exactly what 0070 added."""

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

# Whatever 0070 is chained onto after integration (the lead re-chains migrations).
PARENT = (
    ScriptDirectory.from_config(Config(str(ROOT / "alembic.ini")))
    .get_revision("0070")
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
            " WHERE conname = 'ck_notifications_kind_valid'",
        )
    )
    return set(re.findall(r"'([^']+)'", str(definition)))


def test_0070_backfills_entities_and_extends_live_checks(empty_db: Config) -> None:
    dsn = empty_db.attributes["dsn"]
    assert isinstance(dsn, SecretStr)
    url = dsn.get_secret_value()
    command.upgrade(empty_db, PARENT)
    tenant = uuid.uuid4()
    asyncio.run(
        _run(
            url,
            "INSERT INTO tenants (id, name, slug, status, home_cell, country, base_currency, "
            "timezone, locale, fiscal_year_start_month, trade_roles, legal_name, signatories) "
            "VALUES (:t, 'Synthetic', :slug, 'active', 'it-1', 'IN', 'INR', 'Asia/Kolkata', 'en', "
            "4, '{exporter}', 'Synthetic Exports Pvt Ltd', '[]')",
            t=tenant,
            slug=f"synthetic-{tenant.hex[:8]}",
        )
    )
    requirement = uuid.uuid4()
    asyncio.run(
        _run(
            url,
            "INSERT INTO requirements (id, tenant_id, ref, status, source_channel, received_at, "
            "documents_requested, analysis, trade_direction, version) "
            "VALUES (:r, :t, 'RFQ-1', 'new', 'manual', now(), '{}', '{}', 'export', 1)",
            tenant,
            r=requirement,
            t=tenant,
        )
    )
    # A row whose workspace row is gone still gets an entity (column NOT NULL).
    orphan_tenant, orphan = uuid.uuid4(), uuid.uuid4()
    asyncio.run(
        _run(
            url,
            "INSERT INTO requirements (id, tenant_id, ref, status, source_channel, received_at, "
            "documents_requested, analysis, trade_direction, version) "
            "VALUES (:r, :t, 'RFQ-9', 'new', 'manual', now(), '{}', '{}', 'export', 1)",
            orphan_tenant,
            r=orphan,
            t=orphan_tenant,
        )
    )
    # Another branch extended the notification kinds from the same parent.
    before = _kinds(url) | {"other_branch_kind"}
    listed = ", ".join(f"'{v}'" for v in sorted(before))
    asyncio.run(_run(url, "ALTER TABLE notifications DROP CONSTRAINT ck_notifications_kind_valid"))
    asyncio.run(
        _run(
            url,
            "ALTER TABLE notifications ADD CONSTRAINT ck_notifications_kind_valid "
            f"CHECK (kind IN ({listed}))",
        )
    )

    command.upgrade(empty_db, "0070")
    assert _kinds(url) == before | {"expiry_reminder"}
    [(entity_id, code, legal_name, currency, fy)] = asyncio.run(
        _run(
            url,
            "SELECT id, code, legal_name, base_currency, fiscal_year_start_month "
            "FROM legal_entities WHERE is_default",
            tenant,
        )
    )
    assert (code, legal_name, currency, fy) == ("IN", "Synthetic Exports Pvt Ltd", "INR", 4)
    [(backfilled,)] = asyncio.run(
        _run(url, "SELECT entity_id FROM requirements WHERE id = :r", tenant, r=requirement)
    )
    assert backfilled == entity_id
    [(code,)] = asyncio.run(
        _run(
            url,
            "SELECT le.code FROM requirements r JOIN legal_entities le ON le.id = r.entity_id "
            "WHERE r.id = :r",
            orphan_tenant,
            r=orphan,
        )
    )
    assert code == "MAIN"

    command.downgrade(empty_db, PARENT)
    assert _kinds(url) == before
    [(exists,)] = asyncio.run(_run(url, "SELECT to_regclass('legal_entities') IS NOT NULL"))
    assert exists is False
    [(column,)] = asyncio.run(
        _run(
            url,
            "SELECT count(*) FROM information_schema.columns "
            "WHERE table_name = 'requirements' AND column_name = 'entity_id'",
        )
    )
    assert column == 0
    command.upgrade(empty_db, "head")
