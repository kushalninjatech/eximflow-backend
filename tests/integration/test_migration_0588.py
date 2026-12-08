"""Migration 0588 (#64, ADR 0456): the AI switch and automation CHECKs widen from their live
values to the AG2 keys, `ai_drafts` and `report_question_runs` arrive with forced RLS, and the
downgrade removes only what this migration added (rows first), keeping values other migrations
added. Runs on its own fresh database."""

from __future__ import annotations

import asyncio
import json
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
_SCRIPT = ScriptDirectory(str(ROOT / "alembic")).get_revision("0588")
assert _SCRIPT is not None
PARENT = str(_SCRIPT.down_revision)
TENANT_A = uuid.UUID("01890000-0000-7000-8000-0000000588aa")
TENANT_B = uuid.UUID("01890000-0000-7000-8000-0000000588bb")
DESKS = ("documentation_desk", "logistics_desk", "collections_desk", "sales_desk")
FEATURES = (*DESKS, "form_drafts", "report_questions")
CHECKS = {
    ("ai_feature_settings", "feature"): set(FEATURES),
    ("approvals", "automation"): set(DESKS),
    ("autonomy_policies", "automation"): set(DESKS),
}
NEW_TABLES = ("ai_drafts", "report_question_runs")
OTHER = "some_other_branch"


async def _run(dsn: str, sql: str, tenant: uuid.UUID, params: dict[str, Any]) -> list[Any]:
    engine = create_async_engine(dsn)
    try:
        async with engine.begin() as conn:
            await conn.execute(text(f"SET LOCAL app.tenant_id = '{tenant}'"))
            result = await conn.execute(text(sql), params)
            return list(result.all()) if result.returns_rows else []
    finally:
        await engine.dispose()


def run(dsn: str, sql: str, tenant: uuid.UUID = TENANT_A, **params: Any) -> list[Any]:
    return asyncio.run(_run(dsn, sql, tenant, params))


def _owner(cfg: Config) -> str:
    dsn = cfg.attributes["dsn"]
    assert isinstance(dsn, SecretStr)
    return dsn.get_secret_value()


def _app(owner: str) -> str:
    return owner.replace("eximflow_owner:eximflow_owner@", "eximflow_app:eximflow_app@", 1)


def _values(dsn: str, table: str, column: str) -> set[str]:
    [(definition,)] = run(
        dsn,
        "SELECT pg_get_constraintdef(oid) FROM pg_constraint"
        " WHERE conname = :n AND conrelid = CAST(:t AS regclass)",
        n=f"ck_{table}_{column}_valid",
        t=table,
    )
    return set(re.findall(r"'([^']+)'", str(definition)))


def _widen(dsn: str, table: str, column: str, extra: str) -> None:
    """What another branch from the same parent does: add its own value."""
    allowed = ", ".join(f"'{v}'" for v in sorted(_values(dsn, table, column) | {extra}))
    run(dsn, f"ALTER TABLE {table} DROP CONSTRAINT ck_{table}_{column}_valid")
    run(
        dsn,
        f"ALTER TABLE {table} ADD CONSTRAINT ck_{table}_{column}_valid"
        f" CHECK ({column} IN ({allowed}))",
    )


def _tables(dsn: str) -> set[str]:
    rows = run(
        dsn,
        "SELECT tablename FROM pg_tables WHERE tablename IN ('ai_drafts', 'report_question_runs')",
    )
    return {r[0] for r in rows}


def _feature(dsn: str, feature: str) -> None:
    run(
        dsn,
        "INSERT INTO ai_feature_settings (id, tenant_id, feature, enabled)"
        " VALUES (:id, :t, :f, false)",
        id=uuid.uuid4(),
        t=TENANT_A,
        f=feature,
    )


def _policy(dsn: str, automation: str, action: str) -> uuid.UUID:
    pid = uuid.uuid4()
    run(
        dsn,
        "INSERT INTO autonomy_policies (id, tenant_id, automation, action_type, recipient_class,"
        " level, conditions, consecutive_approved_as_is, approved_as_is_total, edited_total,"
        " rejected_total, version) VALUES (:id, :t, :a, :act, 'customer', 'always_ask',"
        " CAST('{}' AS jsonb), 0, 0, 0, 0, 1)",
        id=pid,
        t=TENANT_A,
        a=automation,
        act=action,
    )
    return pid


def _approval(dsn: str, automation: str, policy: uuid.UUID | None = None) -> None:
    run(
        dsn,
        "INSERT INTO approvals (id, tenant_id, automation, action_type, summary,"
        " recipient_contact_ids, recipient_class, first_contact, payload, reasoning, risk_flags,"
        " scan_findings, inbound_excerpts, route, route_reason, status, version,"
        " autonomy_policy_id)"
        " VALUES (:id, :t, :a, 'send_message', 'Synthetic follow-up',"
        " CAST('{}' AS uuid[]), 'customer', false, CAST(:payload AS jsonb),"
        " CAST('{}' AS jsonb), CAST('{}' AS varchar[]), CAST('[]' AS jsonb),"
        " CAST('{}' AS text[]), 'require_approval', 'no_policy', 'pending', 1, :p)",
        id=uuid.uuid4(),
        t=TENANT_A,
        a=automation,
        p=policy,
        payload=json.dumps({"subject": "Hello", "body": "Synthetic"}),
    )


def _draft(dsn: str, tenant: uuid.UUID) -> None:
    run(
        dsn,
        "INSERT INTO ai_drafts (id, tenant_id, kind, subject_type, subject_id, fields_offered)"
        " VALUES (:id, :t, 'quotation', 'shipment', :sid, 4)",
        tenant,
        id=uuid.uuid4(),
        t=tenant,
        sid=uuid.uuid4(),
    )


def _question(dsn: str, tenant: uuid.UUID) -> None:
    run(
        dsn,
        "INSERT INTO report_question_runs (id, tenant_id, question, report_key, confidence, status)"
        " VALUES (:id, :t, 'Which invoices are overdue?', 'receivables_ageing', 0.9, 'answered')",
        tenant,
        id=uuid.uuid4(),
        t=tenant,
    )


def _count(dsn: str, sql: str, tenant: uuid.UUID = TENANT_A) -> int:
    [(n,)] = run(dsn, sql, tenant)
    return int(n)


def test_ac5_round_trip_with_data(empty_db: Config) -> None:
    dsn = _owner(empty_db)
    command.upgrade(empty_db, PARENT)
    for table, column in CHECKS:
        _widen(dsn, table, column, OTHER)
    before = {key: _values(dsn, *key) for key in CHECKS}
    assert all(not (values & CHECKS[key]) for key, values in before.items())
    _feature(dsn, "purser")
    _approval(dsn, "manual")
    _approval(dsn, "follow_ups")
    _policy(dsn, "follow_ups", "send_reminder")
    assert _tables(dsn) == set()

    command.upgrade(empty_db, "0588")
    for key, added in CHECKS.items():
        assert _values(dsn, *key) == before[key] | added, key
    for feature in FEATURES:
        _feature(dsn, feature)
    for desk in DESKS:
        # Each desk approval points at its policy (a RESTRICT key the downgrade must respect).
        _approval(dsn, desk, _policy(dsn, desk, "send_message"))
    _draft(dsn, TENANT_A)
    _question(dsn, TENANT_A)
    for bad in (
        "INSERT INTO ai_feature_settings (id, tenant_id, feature, enabled)"
        " VALUES (gen_random_uuid(), :t, 'telepathy', true)",
        "INSERT INTO autonomy_policies (id, tenant_id, automation, action_type, recipient_class,"
        " level, conditions, consecutive_approved_as_is, approved_as_is_total, edited_total,"
        " rejected_total, version) VALUES (gen_random_uuid(), :t, 'telepathy', 'send_message',"
        " 'customer', 'always_ask', CAST('{}' AS jsonb), 0, 0, 0, 0, 1)",
        "INSERT INTO ai_drafts (id, tenant_id, kind, status) VALUES"
        " (gen_random_uuid(), :t, 'party', 'saved')",  # saved without decided_at
        "INSERT INTO ai_drafts (id, tenant_id, kind, subject_type) VALUES"
        " (gen_random_uuid(), :t, 'party', 'shipment')",  # half a subject
        "INSERT INTO ai_drafts (id, tenant_id, kind, fields_offered, fields_kept, fields_changed)"
        " VALUES (gen_random_uuid(), :t, 'party', 2, 2, 1)",  # more kept+changed than offered
        "INSERT INTO report_question_runs (id, tenant_id, question, status) VALUES"
        " (gen_random_uuid(), :t, '', 'answered')",
        "INSERT INTO report_question_runs (id, tenant_id, question, confidence, status) VALUES"
        " (gen_random_uuid(), :t, 'Why?', 1.5, 'answered')",
        "INSERT INTO report_question_runs (id, tenant_id, question, status) VALUES"
        " (gen_random_uuid(), :t, 'Why?', 'telepathy')",
    ):
        with pytest.raises(DBAPIError, match="check"):
            run(dsn, bad, t=TENANT_A)
    [(status, offered)] = run(dsn, "SELECT status, fields_offered FROM ai_drafts")
    assert (status, offered) == ("offered", 4)
    [(query,)] = run(dsn, "SELECT query FROM report_question_runs")
    assert query == {}
    for table in NEW_TABLES:
        [(enabled, forced)] = run(
            dsn,
            "SELECT relrowsecurity, relforcerowsecurity FROM pg_class WHERE relname = :t",
            t=table,
        )
        assert (enabled, forced) == (True, True), table

    command.downgrade(empty_db, PARENT)
    assert _tables(dsn) == set()
    assert {key: _values(dsn, *key) for key in CHECKS} == before
    assert [r[0] for r in run(dsn, "SELECT feature FROM ai_feature_settings")] == ["purser"]
    assert sorted(r[0] for r in run(dsn, "SELECT automation FROM approvals")) == [
        "follow_ups",
        "manual",
    ]
    assert [r[0] for r in run(dsn, "SELECT automation FROM autonomy_policies")] == ["follow_ups"]

    command.upgrade(empty_db, "head")
    for key, added in CHECKS.items():
        assert _values(dsn, *key) >= before[key] | added, key
    assert _tables(dsn) == set(NEW_TABLES)


def test_ac5_tenant_isolation(empty_db: Config) -> None:
    owner = _owner(empty_db)
    command.upgrade(empty_db, "head")
    for tenant in (TENANT_A, TENANT_B):
        _draft(owner, tenant)
        _question(owner, tenant)
    app = _app(owner)
    for table in NEW_TABLES:
        assert _count(app, f"SELECT count(*) FROM {table}", TENANT_B) == 1, table
        assert (
            _count(app, f"SELECT count(*) FROM {table} WHERE tenant_id = '{TENANT_A}'", TENANT_B)
            == 0
        ), table
    # Writing a row for another tenant is refused as well.
    for insert in (
        "INSERT INTO ai_drafts (id, tenant_id, kind) VALUES (gen_random_uuid(), :t, 'party')",
        "INSERT INTO report_question_runs (id, tenant_id, question, status)"
        " VALUES (gen_random_uuid(), :t, 'Why?', 'failed')",
    ):
        with pytest.raises(DBAPIError, match="row-level security"):
            run(app, insert, TENANT_B, t=TENANT_A)
