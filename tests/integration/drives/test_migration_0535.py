"""Migration 0535 (ADR 0418): the three drive tables arrive with forced RLS; the approvals and
autonomy-policy CHECKs keep every value they had and gain `save_to_drive` / `own_storage`; the
downgrade removes the rows only those values allow, then exactly those values, then the tables;
and upgrading again works. Runs on its own fresh database."""

from __future__ import annotations

import asyncio
import uuid
from collections.abc import Iterator
from typing import Any

import pytest
from alembic import command
from alembic.config import Config
from alembic.script import ScriptDirectory
from pydantic import SecretStr
from sqlalchemy import text
from sqlalchemy.ext.asyncio import create_async_engine

from app.core.config import Settings
from tests.integration.test_migrations import ROOT, _admin, _with_db

PARENT = str(
    ScriptDirectory.from_config(Config(str(ROOT / "alembic.ini")))
    .get_revision("0535")
    .down_revision
)
TABLES = ("drive_connections", "shipment_drive_syncs", "drive_uploads")
CHECKS = (
    ("approvals", "ck_approvals_action_type_valid", "save_to_drive"),
    ("autonomy_policies", "ck_autonomy_policies_action_type_valid", "save_to_drive"),
    ("approvals", "ck_approvals_recipient_class_valid", "own_storage"),
    ("autonomy_policies", "ck_autonomy_policies_recipient_class_valid", "own_storage"),
)


@pytest.fixture(scope="module")
def db(stack_settings: Settings) -> Iterator[tuple[Config, str]]:
    name = f"mig0535_{uuid.uuid4().hex[:8]}"
    superuser = _with_db(
        stack_settings.postgres_migrate_dsn,
        user="postgres",
        password="postgres",
        database="postgres",
    )
    asyncio.run(_admin(superuser, f"CREATE DATABASE {name} OWNER eximflow_owner"))
    target_super = _with_db(
        stack_settings.postgres_migrate_dsn, user="postgres", password="postgres", database=name
    )
    asyncio.run(
        _admin(
            target_super,
            "ALTER SCHEMA public OWNER TO eximflow_owner",
            "GRANT USAGE ON SCHEMA public TO eximflow_app",
            "REVOKE CREATE ON SCHEMA public FROM PUBLIC",
        )
    )
    cfg = Config(str(ROOT / "alembic.ini"))
    cfg.attributes["dsn"] = SecretStr(
        _with_db(
            stack_settings.postgres_migrate_dsn,
            user="eximflow_owner",
            password="eximflow_owner",
            database=name,
        )
    )
    yield cfg, target_super
    asyncio.run(_admin(superuser, f"DROP DATABASE IF EXISTS {name} WITH (FORCE)"))


async def _run(dsn: str, sql: str, params: dict[str, Any]) -> list[Any]:
    engine = create_async_engine(dsn)
    try:
        async with engine.begin() as conn:
            await conn.execute(text("SET LOCAL session_replication_role = replica"))
            result = await conn.execute(text(sql), params)
            return list(result.all()) if result.returns_rows else []
    finally:
        await engine.dispose()


def run(dsn: str, sql: str, **params: Any) -> list[Any]:
    return asyncio.run(_run(dsn, sql, params))


def definition(dsn: str, table: str, name: str) -> str:
    [(value,)] = run(
        dsn,
        "SELECT pg_get_constraintdef(oid) FROM pg_constraint"
        " WHERE conname = :n AND conrelid = CAST(:t AS regclass)",
        n=name,
        t=table,
    )
    return str(value)


def tables(dsn: str) -> dict[str, tuple[bool, bool]]:
    rows = run(
        dsn,
        "SELECT relname, relrowsecurity, relforcerowsecurity FROM pg_class"
        " WHERE relname = ANY(:names) AND relkind = 'r'",
        names=list(TABLES),
    )
    return {str(r[0]): (bool(r[1]), bool(r[2])) for r in rows}


def insert_policy(dsn: str, action: str, recipient_class: str) -> uuid.UUID:
    pid = uuid.uuid4()
    run(
        dsn,
        "INSERT INTO autonomy_policies (id, tenant_id, automation, action_type, recipient_class,"
        " level, conditions, consecutive_approved_as_is, approved_as_is_total, edited_total,"
        " rejected_total, max_auto_per_day, version)"
        " VALUES (:id, :t, 'document_drafting', :a, :c, 'always_ask', '{}', 0, 0, 0, 0, 10, 1)",
        id=pid,
        t=uuid.uuid4(),
        a=action,
        c=recipient_class,
    )
    return pid


def insert_approval(
    dsn: str, action: str, recipient_class: str, policy_id: uuid.UUID | None = None
) -> None:
    """An approval routed by the policy (`autonomy_policy_id` is RESTRICT, so the
    downgrade must remove the approvals before the policies). A `save_to_drive` approval never
    carries a message (`sends_message` is false), so the messages' RESTRICT key never points at
    one."""
    run(
        dsn,
        "INSERT INTO approvals (id, tenant_id, automation, action_type, summary,"
        " recipient_contact_ids, recipient_class, first_contact, payload, reasoning, risk_flags,"
        " scan_findings, inbound_excerpts, route, route_reason, status, autonomy_policy_id,"
        " version) VALUES (:id, :t, 'document_drafting', :a, 'Synthetic save',"
        " CAST('{}' AS uuid[]), :c, false, CAST('{}' AS jsonb), CAST('{}' AS jsonb),"
        " CAST('{}' AS varchar[]), CAST('[]' AS jsonb), CAST('{}' AS text[]),"
        " 'require_approval', 'no_policy', 'pending', :p, 1)",
        id=uuid.uuid4(),
        t=uuid.uuid4(),
        a=action,
        c=recipient_class,
        p=policy_id,
    )


def approvals(dsn: str) -> set[tuple[str, str]]:
    rows = run(dsn, "SELECT action_type, recipient_class FROM approvals")
    return {(str(r[0]), str(r[1])) for r in rows}


def policies(dsn: str) -> set[tuple[str, str]]:
    rows = run(dsn, "SELECT action_type, recipient_class FROM autonomy_policies")
    return {(str(r[0]), str(r[1])) for r in rows}


def test_ac5_migration_round_trip_keeps_other_values(db: tuple[Config, str]) -> None:
    cfg, su = db
    command.upgrade(cfg, PARENT)
    before = {name: definition(su, table, name) for table, name, _ in CHECKS}
    assert all(value not in before[name] for _, name, value in CHECKS)
    assert tables(su) == {}
    insert_policy(su, "send_reminder", "supplier")

    command.upgrade(cfg, "0535")
    for table, name, value in CHECKS:
        after = definition(su, table, name)
        assert f"'{value}'" in after
        # Every value allowed before is still allowed.
        for old in {v for v in before[name].split("'")[1::2] if v}:
            assert f"'{old}'" in after, (name, old)
    assert "IS NULL" in definition(su, "approvals", "ck_approvals_recipient_class_valid")
    # Forced RLS on every new table.
    assert tables(su) == {t: (True, True) for t in TABLES}
    insert_approval(su, "send_reminder", "supplier")
    drive_policy = insert_policy(su, "save_to_drive", "own_storage")
    insert_approval(su, "save_to_drive", "own_storage", drive_policy)
    assert policies(su) == {("send_reminder", "supplier"), ("save_to_drive", "own_storage")}
    assert approvals(su) == {("send_reminder", "supplier"), ("save_to_drive", "own_storage")}

    command.downgrade(cfg, PARENT)
    assert tables(su) == {}
    # Only the rows the new values allowed went; the CHECKs are back to what they were.
    assert policies(su) == {("send_reminder", "supplier")}
    assert approvals(su) == {("send_reminder", "supplier")}
    for table, name, value in CHECKS:
        assert f"'{value}'" not in definition(su, table, name)
    assert "IS NULL" in definition(su, "approvals", "ck_approvals_recipient_class_valid")

    command.upgrade(cfg, "head")
    assert tables(su) == {t: (True, True) for t in TABLES}
