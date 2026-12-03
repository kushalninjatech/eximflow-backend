"""Migration 0300 (ticket #19): the page CHECKs on saved_views and view_preferences widen to every
list page; downgrade removes only rows on the new keys. Runs on its own fresh database."""

from __future__ import annotations

import asyncio
import uuid
from collections.abc import Iterator

import pytest
from alembic import command
from alembic.config import Config
from pydantic import SecretStr
from sqlalchemy import text

from app.core.config import Settings
from tests.integration.test_migrations import ROOT, _admin, _with_db


@pytest.fixture(scope="module")
def db(stack_settings: Settings) -> Iterator[tuple[Config, str, str]]:
    name = f"mig0300_{uuid.uuid4().hex[:8]}"
    dsn = stack_settings.postgres_migrate_dsn
    superuser = ("postgres", "postgres")  # the container's superuser (synthetic test stack)

    def at(database: str, role: tuple[str, str] = superuser) -> str:
        return _with_db(dsn, user=role[0], password=role[1], database=database)

    asyncio.run(_admin(at("postgres"), f"CREATE DATABASE {name} OWNER eximflow_owner"))
    asyncio.run(
        _admin(
            at(name),
            "ALTER SCHEMA public OWNER TO eximflow_owner",
            "GRANT USAGE ON SCHEMA public TO eximflow_app",
            "REVOKE CREATE ON SCHEMA public FROM PUBLIC",
        )
    )
    cfg = Config(str(ROOT / "alembic.ini"))
    owner = at(name, ("eximflow_owner", "eximflow_owner"))
    cfg.attributes["dsn"] = SecretStr(owner)
    yield cfg, owner, at(name)
    asyncio.run(_admin(at("postgres"), f"DROP DATABASE IF EXISTS {name} WITH (FORCE)"))


async def _rows(dsn: str, sql: str) -> list[tuple[object, ...]]:
    from sqlalchemy.ext.asyncio import create_async_engine

    engine = create_async_engine(dsn)
    try:
        async with engine.connect() as conn:
            return [tuple(r) for r in (await conn.execute(text(sql))).all()]
    finally:
        await engine.dispose()


def _checks(dsn: str) -> dict[str, str]:
    rows = asyncio.run(
        _rows(
            dsn,
            "SELECT conname, pg_get_constraintdef(oid) FROM pg_constraint "
            "WHERE conname IN ('ck_saved_views_page_valid', 'ck_view_preferences_page_valid')",
        )
    )
    return {str(n): str(d) for n, d in rows}


def _heads(cfg: Config) -> list[str]:
    from alembic.script import ScriptDirectory

    return list(ScriptDirectory.from_config(cfg).get_heads())


def test_ac4_upgrade_downgrade_keeps_old_rows(db: tuple[Config, str, str]) -> None:
    cfg, owner, superuser = db
    assert _heads(cfg) == ["0300"]
    command.upgrade(cfg, "0352")
    before = _checks(owner)
    assert "'shipments'" in before["ck_saved_views_page_valid"]
    assert "'vendor-bills'" not in before["ck_saved_views_page_valid"]

    # Empty database round trip.
    command.upgrade(cfg, "0300")
    command.downgrade(cfg, "0352")
    assert _checks(owner) == before

    # Rows on old keys exist before the upgrade.
    asyncio.run(
        _admin(
            superuser,
            "INSERT INTO tenants (id, name, slug, status, home_cell, country, base_currency, "
            "timezone, locale, fiscal_year_start_month, trade_roles, signatories) VALUES "
            "('00000000-0000-0000-0000-0000000000a1', 'syn', 'syn', 'active', 'it-1', 'IN', "
            "'USD', 'UTC', 'en', 1, ARRAY['exporter'], '[]'::jsonb)",
            "INSERT INTO saved_views (id, tenant_id, page, name, scope, layout, filters, "
            "show_empty, version) VALUES (gen_random_uuid(), '00000000-0000-0000-0000-0000000000a1', "
            "'shipments', 'old', 'team', 'list', '{}'::jsonb, false, 1)",
            "INSERT INTO view_preferences (id, tenant_id, page, layout, filters, show_empty, "
            "user_id) VALUES (gen_random_uuid(), '00000000-0000-0000-0000-0000000000a1', "
            "'orders', 'list', '{}'::jsonb, false, NULL)",
        )
    )
    command.upgrade(cfg, "0300")
    after = _checks(owner)
    for table in ("saved_views", "view_preferences"):
        definition = after[f"ck_{table}_page_valid"]
        for page in ("shipments", "report:order-book", "vendor-bills", "voice-notes", "stock"):
            assert f"'{page}'" in definition
    asyncio.run(
        _admin(
            superuser,
            "INSERT INTO saved_views (id, tenant_id, page, name, scope, layout, filters, "
            "show_empty, version) VALUES (gen_random_uuid(), '00000000-0000-0000-0000-0000000000a1', "
            "'vendor-bills', 'new', 'team', 'list', '{}'::jsonb, false, 1)",
            "INSERT INTO view_preferences (id, tenant_id, page, layout, filters, show_empty, "
            "user_id) VALUES (gen_random_uuid(), '00000000-0000-0000-0000-0000000000a1', "
            "'stock', 'list', '{}'::jsonb, false, NULL)",
        )
    )

    command.downgrade(cfg, "0352")
    assert _checks(owner) == before
    assert asyncio.run(_rows(superuser, "SELECT page FROM saved_views")) == [("shipments",)]
    assert asyncio.run(_rows(superuser, "SELECT page FROM view_preferences")) == [("orders",)]
    forced = asyncio.run(
        _rows(
            owner,
            "SELECT relname, relforcerowsecurity FROM pg_class "
            "WHERE relname IN ('saved_views', 'view_preferences') ORDER BY relname",
        )
    )
    assert forced == [("saved_views", True), ("view_preferences", True)]
    command.upgrade(cfg, "head")
