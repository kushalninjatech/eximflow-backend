"""Migration 0531 (cases): `cases`, `case_links` and `case_settings` arrive with forced RLS and the
tenant policy, `case` is added to the subject CHECKs other migrations left (values another branch
added survive), and the downgrade removes only what it added."""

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

SCRIPT = ScriptDirectory.from_config(Config(str(ROOT / "alembic.ini")))
PARENT = SCRIPT.get_revision("0531").down_revision
OURS = {"case"}
SUBJECT_TABLES = (
    "comments",
    "file_links",
    "interactions",
    "outbound_messages",
    "message_templates",
    "desk_cases",
)
NEW_TABLES = {"cases", "case_links", "case_settings"}


async def _run(dsn: str, sql: str) -> list[Any]:
    engine = create_async_engine(dsn)
    try:
        async with engine.begin() as conn:
            await conn.execute(text(f"SET LOCAL app.tenant_id = '{uuid.uuid4()}'"))
            result = await conn.execute(text(sql))
            return list(result.all()) if result.returns_rows else []
    finally:
        await engine.dispose()


def _definition(url: str, table: str) -> str:
    [(definition,)] = asyncio.run(
        _run(
            url,
            "SELECT pg_get_constraintdef(oid) FROM pg_constraint"
            f" WHERE conname = 'ck_{table}_subject_type_valid'"
            f" AND conrelid = CAST('{table}' AS regclass)",
        )
    )
    return str(definition)


def _values(url: str, table: str) -> set[str]:
    return set(re.findall(r"'([^']+)'", _definition(url, table)))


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


_FILLERS = {
    "uuid": "gen_random_uuid()",
    "text": "'x'",
    "character varying": "'x'",
    "timestamp with time zone": "now()",
    "timestamp without time zone": "now()",
    "integer": "1",
    "bigint": "1",
    "smallint": "1",
    "boolean": "false",
    "jsonb": "'{}'::jsonb",
    "json": "'{}'::json",
    "ARRAY": "'{}'",
    "date": "current_date",
}


async def _insert_row(dsn: str, table: str, tenant: uuid.UUID, given: dict[str, str]) -> None:
    """One row with every required column filled (its foreign keys are dropped first)."""
    engine = create_async_engine(dsn)
    try:
        async with engine.begin() as conn:
            await conn.execute(text(f"SET LOCAL app.tenant_id = '{tenant}'"))
            # The scratch database is thrown away: drop the foreign keys so the row stands alone.
            fks = (
                await conn.execute(
                    text(
                        "SELECT conname FROM pg_constraint"
                        " WHERE conrelid = CAST(:t AS regclass) AND contype = 'f'"
                    ),
                    {"t": table},
                )
            ).scalars()
            for name in list(fks):
                await conn.execute(text(f'ALTER TABLE {table} DROP CONSTRAINT "{name}"'))
            cols = (
                await conn.execute(
                    text(
                        "SELECT column_name, data_type FROM information_schema.columns"
                        " WHERE table_schema = 'public' AND table_name = :t"
                        " AND is_nullable = 'NO' AND column_default IS NULL"
                        " AND is_generated = 'NEVER'"
                    ),
                    {"t": table},
                )
            ).all()
            values = {c: _FILLERS[str(d)] for c, d in cols}
            values.update(given)
            values["tenant_id"] = f"'{tenant}'"
            await conn.execute(
                text(
                    f"INSERT INTO {table} ({', '.join(values)}) VALUES ({', '.join(values.values())})"
                )
            )
    finally:
        await engine.dispose()


def _seed_case_rows(url: str) -> None:
    """Rows about a case in the tables the downgrade clears before it re-adds the CHECKs."""
    tenant = uuid.uuid4()
    asyncio.run(_insert_row(url, "comments", tenant, {"subject_type": "'case'"}))
    asyncio.run(
        _insert_row(
            url,
            "tasks",
            tenant,
            {
                "record_type": "'case'",
                "assignee_type": "'human'",
                "status": "'open'",
                "source": "'manual'",
            },
        )
    )
    asyncio.run(
        _insert_row(
            url,
            "timers",
            tenant,
            {"kind": "'case.overdue'", "status": "'pending'", "subject_type": "'case'"},
        )
    )


def test_migration_0531_round_trip(empty_db: Config) -> None:
    dsn = empty_db.attributes["dsn"]
    assert isinstance(dsn, SecretStr)
    url = dsn.get_secret_value()
    assert PARENT is not None
    command.upgrade(empty_db, PARENT)
    # Another branch added a record kind to comments from the same parent.
    allowed = ", ".join(f"'{v}'" for v in sorted(_values(url, "comments") | {"other_kind"}))
    asyncio.run(_run(url, "ALTER TABLE comments DROP CONSTRAINT ck_comments_subject_type_valid"))
    asyncio.run(
        _run(
            url,
            "ALTER TABLE comments ADD CONSTRAINT ck_comments_subject_type_valid"
            f" CHECK (subject_type IN ({allowed}))",
        )
    )
    before = {t: _values(url, t) for t in SUBJECT_TABLES}
    assert "other_kind" in before["comments"]
    assert not any(OURS & v for v in before.values())
    assert not NEW_TABLES & set(_rls(url))

    command.upgrade(empty_db, "0531")
    for table in SUBJECT_TABLES:
        assert _values(url, table) == before[table] | OURS, table
    assert "IS NULL" in _definition(url, "message_templates")
    rls = _rls(url)
    for table in NEW_TABLES:
        assert rls[table] == (True, True, True), table
    triggers = asyncio.run(
        _run(url, "SELECT tgname FROM pg_trigger WHERE tgrelid = 'cases'::regclass")
    )
    assert ("trg_cases_entity",) in [tuple(r) for r in triggers]

    _seed_case_rows(url)
    command.downgrade(empty_db, PARENT)
    for table in SUBJECT_TABLES:
        assert _values(url, table) == before[table], table
    assert not NEW_TABLES & set(_rls(url))

    command.upgrade(empty_db, "head")
    assert set(_rls(url)) >= NEW_TABLES
