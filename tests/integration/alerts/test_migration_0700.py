"""Migration 0700 (alerts feed, #651): creates `alert_states` with forced RLS, the kind CHECK, the
unique key and assignee indexes and the FK to users, and widens the `notifications.kind` CHECK by
exactly `alert_assigned`; the downgrade removes them (deleting those notifications first)."""

from __future__ import annotations

import asyncio
import importlib.util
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

from app.core.alert_constants import AlertKind
from tests.integration.test_migrations import ROOT, empty_db

__all__ = ["empty_db"]

PARENT = str(
    ScriptDirectory.from_config(Config(str(ROOT / "alembic.ini")))
    .get_revision("0700")
    .down_revision
)
KIND = "alert_assigned"
TABLE = "alert_states"


async def _run(dsn: str, sql: str, **params: Any) -> list[Any]:
    engine = create_async_engine(dsn)
    tenant = params.pop("_tenant", uuid.uuid4())
    try:
        async with engine.begin() as conn:
            await conn.execute(text(f"SET LOCAL app.tenant_id = '{tenant}'"))
            result = await conn.execute(text(sql), params)
            return list(result.all()) if result.returns_rows else []
    finally:
        await engine.dispose()


def _query(url: str, sql: str, **params: Any) -> list[Any]:
    return asyncio.run(_run(url, sql, **params))


_FILL = {
    "uuid": "gen_random_uuid()",
    "text": "'x'",
    "character varying": "'x'",
    "integer": "0",
    "bigint": "0",
    "smallint": "0",
    "numeric": "0",
    "boolean": "false",
    "jsonb": "'{}'::jsonb",
    "timestamp with time zone": "now()",
    "date": "current_date",
    "ARRAY": "'{}'",
    "bytea": "'\\x00'::bytea",
}


def _insert(url: str, table: str, tenant: uuid.UUID, **given: Any) -> None:
    """Insert one synthetic row; `given` holds the columns a CHECK or FK cares about, every other
    NOT NULL column without a default is filled generically."""
    cols = _query(
        url,
        "SELECT column_name, data_type FROM information_schema.columns WHERE table_name = :t"
        " AND is_nullable = 'NO' AND column_default IS NULL AND is_generated = 'NEVER'",
        t=table,
    )
    values = {c: (f":{c}" if c in given else _FILL[str(d)]) for c, d in cols}
    for c in given:
        values.setdefault(c, f":{c}")
    names = ", ".join(values)
    _query(
        url,
        f"INSERT INTO {table} ({names}) VALUES ({', '.join(values.values())})",
        _tenant=tenant,
        **given,
    )


def _allowed(url: str) -> set[str]:
    [(definition,)] = _query(
        url,
        "SELECT pg_get_constraintdef(oid) FROM pg_constraint"
        " WHERE conname = 'ck_notifications_kind_valid'",
    )
    return set(re.findall(r"'([^']+)'", str(definition)))


def _set_kinds(url: str, values: list[str]) -> None:
    allowed = ", ".join(f"'{v}'" for v in values)
    _query(url, "ALTER TABLE notifications DROP CONSTRAINT ck_notifications_kind_valid")
    _query(
        url,
        "ALTER TABLE notifications ADD CONSTRAINT ck_notifications_kind_valid"
        f" CHECK (kind IN ({allowed}))",
    )


def _has_table(url: str) -> bool:
    return bool(_query(url, "SELECT 1 FROM pg_tables WHERE tablename = :t", t=TABLE))


def test_round_trip(empty_db: Config) -> None:
    dsn = empty_db.attributes["dsn"]
    assert isinstance(dsn, SecretStr)
    url = dsn.get_secret_value()

    command.upgrade(empty_db, PARENT)
    before = _allowed(url)
    assert KIND not in before
    assert not _has_table(url)

    command.upgrade(empty_db, "0700")
    assert _has_table(url)
    assert _allowed(url) == before | {KIND}

    # Forced row-level security, the CHECK on the kind, the indexes and the FK to users.
    assert _query(
        url,
        "SELECT relrowsecurity, relforcerowsecurity FROM pg_class WHERE relname = :t",
        t=TABLE,
    ) == [(True, True)]
    assert _query(url, "SELECT policyname FROM pg_policies WHERE tablename = :t", t=TABLE) == [
        ("tenant_isolation",)
    ]
    [(kind_check,)] = _query(
        url,
        "SELECT pg_get_constraintdef(oid) FROM pg_constraint"
        " WHERE conname = 'ck_alert_states_kind_valid'",
    )
    # --- #885: the CHECK at 0700 holds 0700's own KINDS (later migrations add kinds).
    spec_0700 = importlib.util.spec_from_file_location(
        "migration_0700", ROOT / "alembic" / "versions" / "0700_alert_states.py"
    )
    assert spec_0700 is not None
    assert spec_0700.loader is not None
    m0700 = importlib.util.module_from_spec(spec_0700)
    spec_0700.loader.exec_module(m0700)
    assert set(re.findall(r"'([^']+)'", str(kind_check))) == set(m0700.KINDS)
    assert set(m0700.KINDS) <= {k.value for k in AlertKind}
    # --- end #885
    [(unique,)] = _query(
        url, "SELECT indexdef FROM pg_indexes WHERE indexname = 'uq_alert_states_tenant_key'"
    )
    assert "UNIQUE" in unique
    assert "(tenant_id, alert_key)" in unique
    [(assignee,)] = _query(
        url, "SELECT indexdef FROM pg_indexes WHERE indexname = 'ix_alert_states_assignee'"
    )
    assert "(tenant_id, assignee_user_id)" in assignee
    [(fk,)] = _query(
        url,
        "SELECT pg_get_constraintdef(oid) FROM pg_constraint"
        " WHERE conname = 'fk_alert_states_assignee_user_id_users'",
    )
    assert "REFERENCES users(id)" in fk
    assert "ON DELETE SET NULL" in fk

    # A row per key; a second row for the same key in the workspace is refused; so is a kind the
    # feed does not declare.
    tenant, user_id = uuid.uuid4(), uuid.uuid4()
    _insert(url, "tenants", tenant, id=tenant, fiscal_year_start_month=1, status="active")
    _insert(url, "users", tenant, id=user_id)
    subject = uuid.uuid4()
    key = f"lot_expiring_unallocated:lot:{subject}"
    row: dict[str, Any] = {
        "id": uuid.uuid4(),
        "tenant_id": tenant,
        "alert_key": key,
        "kind": "lot_expiring_unallocated",
        "subject_type": "lot",
        "subject_id": subject,
    }
    _insert(url, TABLE, tenant, **row)
    with pytest.raises(DBAPIError):
        _insert(url, TABLE, tenant, **{**row, "id": uuid.uuid4()})
    with pytest.raises(DBAPIError):
        _insert(
            url,
            TABLE,
            tenant,
            **{**row, "id": uuid.uuid4(), "alert_key": "x:y:z", "kind": "no_such_kind"},
        )
    notification_id = uuid.uuid4()
    _insert(
        url,
        "notifications",
        tenant,
        id=notification_id,
        tenant_id=tenant,
        recipient_id=user_id,
        kind=KIND,
    )

    # A value another migration adds after 0700 must survive the downgrade's shrink.
    dummy = "zz_later_kind"
    _set_kinds(url, [*sorted(_allowed(url)), dummy])

    command.downgrade(empty_db, PARENT)
    assert not _has_table(url)
    assert _allowed(url) == before | {dummy}
    _set_kinds(url, sorted(before))
    # The downgrade deleted the alert_assigned notification (it could not stay under the old CHECK).
    assert not _query(
        url, "SELECT 1 FROM notifications WHERE id = :i", i=notification_id, _tenant=tenant
    )
    command.upgrade(empty_db, "head")
    assert _has_table(url)
    assert KIND in _allowed(url)
