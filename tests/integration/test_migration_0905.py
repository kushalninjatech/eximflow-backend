"""Migration 0905 (#314, ADR 0394 Licences): `exports.report` accepts `licences` and the page CHECKs
on `saved_views` and `view_preferences` accept `report:licences`, keeping every other allowed value.
The downgrade deletes only the rows on the new values and recreates the CHECKs without exactly
those values; forced row security is back on afterwards. Runs on its own fresh database (never
the shared one); rows are seeded as the superuser."""

from __future__ import annotations

import asyncio
import re
import uuid
from collections.abc import Iterator

import pytest
from alembic import command
from alembic.config import Config
from alembic.script import ScriptDirectory
from pydantic import SecretStr
from sqlalchemy import text
from sqlalchemy.ext.asyncio import create_async_engine

from app.core.config import Settings
from tests.integration.test_migrations import ROOT, _admin, _with_db

REVISION = "0905"
# (table, constraint, the new value, an older value that must stay)
CHECKS = (
    ("exports", "ck_exports_report_valid", "licences", "lc"),
    ("saved_views", "ck_saved_views_page_valid", "report:licences", "report:margin"),
    ("view_preferences", "ck_view_preferences_page_valid", "report:licences", "shipments"),
)
TENANT = "00000000-0000-0000-0000-000000000905"


@pytest.fixture(scope="module")
def db(stack_settings: Settings) -> Iterator[tuple[Config, str, str]]:
    name = f"mig0905_{uuid.uuid4().hex[:8]}"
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
    engine = create_async_engine(dsn)
    try:
        async with engine.connect() as conn:
            return [tuple(r) for r in (await conn.execute(text(sql))).all()]
    finally:
        await engine.dispose()


def _checks(dsn: str) -> dict[str, str]:
    names = ", ".join(f"'{c}'" for _, c, _, _ in CHECKS)
    rows = asyncio.run(
        _rows(
            dsn,
            f"SELECT conname, pg_get_constraintdef(oid) FROM pg_constraint WHERE conname IN ({names})",
        )
    )
    return {str(n): str(d) for n, d in rows}


def _export(report: str) -> str:
    return (
        "INSERT INTO exports (id, tenant_id, resource, format, filters, columns, status, report, "
        f"created_at, updated_at) VALUES (gen_random_uuid(), '{TENANT}', 'report', 'xlsx', "
        f"'{{}}'::jsonb, ARRAY[]::varchar[], 'queued', '{report}', now(), now())"
    )


def _view(page: str, name: str) -> str:
    return (
        "INSERT INTO saved_views (id, tenant_id, page, name, scope, layout, filters, show_empty, "
        f"version) VALUES (gen_random_uuid(), '{TENANT}', '{page}', '{name}', 'team', 'list', "
        "'{}'::jsonb, false, 1)"
    )


def _preference(page: str) -> str:
    return (
        "INSERT INTO view_preferences (id, tenant_id, page, layout, filters, show_empty, user_id) "
        f"VALUES (gen_random_uuid(), '{TENANT}', '{page}', 'list', '{{}}'::jsonb, false, NULL)"
    )


def _values(definition: str) -> list[str]:
    return re.findall(r"'([^']+)'", definition)


def test_migration_0905_round_trip_keeps_other_values_and_rows(
    db: tuple[Config, str, str],
) -> None:
    cfg, owner, superuser = db
    script = ScriptDirectory.from_config(cfg)
    assert len(script.get_heads()) == 1
    previous = script.get_revision(REVISION).down_revision
    assert isinstance(previous, str)
    try:
        command.upgrade(cfg, previous)
        before = _checks(owner)
        assert set(before) == {c for _, c, _, _ in CHECKS}
        for _, name, new, old in CHECKS:
            assert f"'{old}'" in before[name]
            assert f"'{new}'" not in before[name]

        asyncio.run(
            _admin(
                superuser,
                "INSERT INTO tenants (id, name, slug, status, home_cell, country, base_currency, "
                "timezone, locale, fiscal_year_start_month, trade_roles, signatories) VALUES "
                f"('{TENANT}', 'syn', 'syn-0905', 'active', 'it-1', 'IN', "
                "'INR', 'UTC', 'en', 4, ARRAY['exporter'], '[]'::jsonb)",
                _export("lc"),
                _view("report:margin", "old"),
                _preference("shipments"),
            )
        )

        command.upgrade(cfg, REVISION)
        after = _checks(owner)
        for _, name, new, _ in CHECKS:
            # Exactly the new value added: every value allowed before is still allowed.
            assert after[name] != before[name]
            allowed_before = set(_values(before[name]))
            assert set(_values(after[name])) == allowed_before | {new}, name
        asyncio.run(
            _admin(
                superuser,
                _export("licences"),
                _view("report:licences", "new"),
                _preference("report:licences"),
            )
        )

        command.downgrade(cfg, REVISION)
        command.downgrade(cfg, previous)
        assert _checks(owner) == before
        assert asyncio.run(_rows(superuser, "SELECT report FROM exports")) == [("lc",)]
        assert asyncio.run(_rows(superuser, "SELECT page FROM saved_views")) == [("report:margin",)]
        assert asyncio.run(_rows(superuser, "SELECT page FROM view_preferences")) == [
            ("shipments",)
        ]
        forced = asyncio.run(
            _rows(
                owner,
                "SELECT relname, relforcerowsecurity FROM pg_class WHERE relname IN "
                "('exports', 'saved_views', 'view_preferences') ORDER BY relname",
            )
        )
        assert forced == [("exports", True), ("saved_views", True), ("view_preferences", True)]
    finally:
        command.upgrade(cfg, "head")
