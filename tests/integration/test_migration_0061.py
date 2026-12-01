"""Migration 0061 (ADR 0120): existing workspaces in a listed country are flagged for review with a
log row, never deleted or suspended; downgrade removes only what 0061 added. Runs on its own fresh
database, so the shared test database is never touched."""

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
def db(stack_settings: Settings) -> Iterator[tuple[Config, str]]:
    name = f"mig0061_{uuid.uuid4().hex[:8]}"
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
    yield cfg, owner
    asyncio.run(_admin(at("postgres"), f"DROP DATABASE IF EXISTS {name} WITH (FORCE)"))


async def _rows(dsn: str, sql: str) -> list[tuple[object, ...]]:
    from sqlalchemy.ext.asyncio import create_async_engine

    engine = create_async_engine(dsn)
    try:
        async with engine.connect() as conn:
            return [tuple(r) for r in (await conn.execute(text(sql))).all()]
    finally:
        await engine.dispose()


def _tenant(slug: str, country: str, status: str = "active") -> str:
    return (
        "INSERT INTO tenants (id, name, slug, status, home_cell, country, base_currency, "
        "timezone, locale, fiscal_year_start_month, trade_roles, signatories) VALUES "
        f"(gen_random_uuid(), '{slug}', '{slug}', '{status}', 'it-1', '{country}', 'USD', "
        "'UTC', 'en', 1, ARRAY['exporter'], '[]'::jsonb)"
    )


def test_existing_listed_workspaces_are_flagged_for_review(db: tuple[Config, str]) -> None:
    cfg, dsn = db
    command.upgrade(cfg, "0057")
    asyncio.run(
        _admin(
            dsn,
            _tenant("syn-ir", "IR"),
            _tenant("syn-by", "BY"),
            _tenant("syn-in", "IN"),
            _tenant("syn-cu-deleted", "CU", status="deleted"),
        )
    )
    command.upgrade(cfg, "0061")
    tenants = asyncio.run(
        _rows(
            dsn,
            "SELECT slug, status, screening_status, screening_jurisdiction, "
            "screening_list_version::text FROM tenants ORDER BY slug",
        )
    )
    assert tenants == [
        ("syn-by", "active", "review", "BY", "2026-12-02"),
        ("syn-cu-deleted", "deleted", "clear", None, None),
        ("syn-in", "active", "clear", None, None),
        ("syn-ir", "active", "review", "IR", "2026-12-02"),
    ]
    log = asyncio.run(
        _rows(
            dsn,
            "SELECT workspace_name, decision, source, action, jurisdiction "
            "FROM signup_screenings ORDER BY workspace_name",
        )
    )
    assert log == [
        ("syn-by", "review", "rescreen", "review", "BY"),
        ("syn-ir", "review", "rescreen", "refuse", "IR"),
    ]
    command.downgrade(cfg, "0057")
    remaining = asyncio.run(_rows(dsn, "SELECT count(*) FROM tenants"))
    assert remaining == [(4,)]  # nothing deleted, in either direction
    command.upgrade(cfg, "head")
