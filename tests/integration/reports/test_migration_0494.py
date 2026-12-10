"""Migration 0494 (#264, ADR 0393): `report_schedules` and `report_schedule_runs` arrive with
forced RLS, their CHECKs and indexes; approvals and autonomy policies learn the never-automatic
`approve_report_schedule` while the action types other migrations added stay (AC9: no policy row
above `always_ask` and no policy-decided approval for it); the downgrade refuses while a schedule
or an `approve_report_schedule` approval exists, then returns the CHECKs to their prior live
values (AC8). Runs on its own fresh database; rows are seeded as the superuser with foreign-key
triggers off."""

from __future__ import annotations

import asyncio
import json
import uuid
from collections.abc import Iterator

import pytest
from alembic import command
from alembic.config import Config
from alembic.script import ScriptDirectory
from pydantic import SecretStr
from sqlalchemy.exc import IntegrityError

from app.core.config import Settings
from tests.integration.lc.test_migration_0498 import checks, run, scalar
from tests.integration.test_migrations import ROOT, _admin, _with_db

PARENT = str(
    ScriptDirectory.from_config(Config(str(ROOT / "alembic.ini")))
    .get_revision("0494")
    .down_revision
)
TENANT = uuid.uuid4()
ACTION = "approve_report_schedule"
TABLES = ("report_schedules", "report_schedule_runs")


@pytest.fixture(scope="module")
def db(stack_settings: Settings) -> Iterator[tuple[Config, str]]:
    name = f"mig0494_{uuid.uuid4().hex[:8]}"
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


def action_checks(dsn: str) -> dict[str, str]:
    approvals = checks(dsn, "approvals")
    policies = checks(dsn, "autonomy_policies")
    return {
        "approvals_action": approvals["ck_approvals_action_type_valid"],
        "approvals_never": approvals["ck_approvals_auto_only_when_allowed"],
        "policies_action": policies["ck_autonomy_policies_action_type_valid"],
        "policies_never": policies["ck_autonomy_policies_never_automatic"],
    }


def exists(dsn: str, table: str) -> bool:
    return bool(scalar(dsn, "SELECT to_regclass(:t) IS NOT NULL", t=table))


def insert_schedule(dsn: str, **overrides: object) -> uuid.UUID:
    sid = uuid.uuid4()
    values: dict[str, object] = {
        "id": sid,
        "t": TENANT,
        "name": "Weekly order book",
        "format": "xlsx",
        "status": "active",
        "by": uuid.uuid4(),
    }
    values.update(overrides)
    run(
        dsn,
        "INSERT INTO report_schedules (id, tenant_id, name, target, cadence, format, recipients,"
        " status, created_by, version) VALUES (:id, :t, :name,"
        " CAST(:target AS jsonb), CAST(:cadence AS jsonb), :format, CAST('[]' AS jsonb), :status,"
        " :by, 1)",
        target=json.dumps({"kind": "report", "report_key": "order-book"}),
        cadence=json.dumps({"frequency": "daily", "time": "09:00", "timezone": "UTC"}),
        **values,
    )
    return sid


def insert_run(dsn: str, schedule: uuid.UUID, **overrides: object) -> None:
    values: dict[str, object] = {"status": "sent", "trigger": "schedule"}
    values.update(overrides)
    run(
        dsn,
        "INSERT INTO report_schedule_runs (id, tenant_id, schedule_id, ran_at, status,"
        " recipient_count, trigger) VALUES (gen_random_uuid(), :t, :s, now(), :status, 2,"
        " :trigger)",
        t=TENANT,
        s=schedule,
        **values,
    )


def insert_approval(dsn: str, action: str, *, policy: uuid.UUID | None = None) -> uuid.UUID:
    aid = uuid.uuid4()
    run(
        dsn,
        "INSERT INTO approvals (id, tenant_id, automation, action_type, status, summary, payload,"
        " reasoning, recipient_contact_ids, first_contact, risk_flags, scan_findings,"
        " inbound_excerpts, route, route_reason, recipient_class, autonomy_policy_id, version)"
        " VALUES (:id, :t, 'purser', :action, 'pending', 'synthetic', '{}', '{}', '{}', false,"
        " '{}', '[]', '{}', 'require_approval', 'never_automatic', 'other', :policy, 1)",
        id=aid,
        t=TENANT,
        action=action,
        policy=policy,
    )
    return aid


def insert_policy(dsn: str, action: str, level: str, cls: str = "other") -> uuid.UUID:
    pid = uuid.uuid4()
    run(
        dsn,
        "INSERT INTO autonomy_policies (id, tenant_id, automation, action_type, recipient_class,"
        " level, conditions, consecutive_approved_as_is, approved_as_is_total, edited_total,"
        " rejected_total, version) VALUES (:id, :t, 'purser', :action, :cls, :level,"
        " CAST('{}' AS jsonb), 0, 0, 0, 0, 1)",
        id=pid,
        t=TENANT,
        action=action,
        level=level,
        cls=cls,
    )
    return pid


def test_migration_0494_round_trip_never_automatic_and_refusal(db: tuple[Config, str]) -> None:
    cfg, su = db
    command.upgrade(cfg, PARENT)
    before = action_checks(su)
    assert not any(exists(su, t) for t in TABLES)
    assert all(f"'{ACTION}'" not in definition for definition in before.values())
    # What earlier migrations added is there before and must stay.
    for kept in ("'verify_agent_endpoint'", "'accept_lc_discrepancies'"):
        assert all(kept in definition for definition in before.values())

    command.upgrade(cfg, "0494")
    after = action_checks(su)
    assert all(f"'{ACTION}'" in definition for definition in after.values())
    for kept in ("'verify_agent_endpoint'", "'accept_lc_discrepancies'"):
        assert all(kept in definition for definition in after.values())
    for table in TABLES:
        assert exists(su, table)
        assert scalar(
            su,
            "SELECT relrowsecurity AND relforcerowsecurity FROM pg_class WHERE relname = :t",
            t=table,
        )
        assert (
            scalar(
                su,
                "SELECT count(*) FROM pg_policies WHERE tablename = :t AND policyname ="
                " 'tenant_isolation'",
                t=table,
            )
            == 1
        )
    assert {
        "ck_report_schedules_status_valid",
        "ck_report_schedules_name_not_blank",
        "ck_report_schedules_format_valid",
    } <= set(checks(su, "report_schedules"))
    indexes = {
        r[0]
        for r in run(
            su,
            "SELECT indexname FROM pg_indexes WHERE tablename IN"
            " ('report_schedules', 'report_schedule_runs')",
        )
    }
    assert {"ix_report_schedules_due", "ix_report_schedule_runs_schedule"} <= indexes
    assert "WHERE (archived_at IS NULL)" in scalar(
        su, "SELECT indexdef FROM pg_indexes WHERE indexname = 'ix_report_schedules_due'"
    )

    # The table CHECKs hold.
    schedule = insert_schedule(su)
    for bad, constraint in (
        ({"status": "running"}, "ck_report_schedules_status_valid"),
        ({"format": "docx"}, "ck_report_schedules_format_valid"),
        ({"name": "  "}, "ck_report_schedules_name_not_blank"),
    ):
        with pytest.raises(IntegrityError, match=constraint):
            insert_schedule(su, **bad)
    insert_run(su, schedule)
    for bad_run, constraint in (
        ({"status": "queued"}, "ck_report_schedule_runs_status_valid"),
        ({"trigger": "cron"}, "ck_report_schedule_runs_trigger_valid"),
    ):
        with pytest.raises(IntegrityError, match=constraint):
            insert_run(su, schedule, **bad_run)

    # AC9: the database refuses a policy above always_ask, and a policy-decided approval. Each
    # refused row has a key of its own (another recipient class), so only the never-automatic
    # CHECK can refuse it, never the (tenant, automation, action, class) unique constraint.
    for level, cls in (("ask_if_unsure", "customer"), ("act_then_tell", "supplier")):
        with pytest.raises(IntegrityError, match="ck_autonomy_policies_never_automatic"):
            insert_policy(su, ACTION, level, cls)
    insert_policy(su, ACTION, "always_ask")
    with pytest.raises(IntegrityError, match="ck_approvals_auto_only_when_allowed"):
        insert_approval(su, ACTION, policy=uuid.uuid4())
    # The same policy-decided approval for an action that may run on its own is accepted: the
    # refusal above is the never-automatic list, not the shape of the row.
    control = insert_approval(su, "finalize_document", policy=uuid.uuid4())
    run(su, "DELETE FROM approvals WHERE id = :i", i=control)

    # A schedule blocks the downgrade, with a clear message; nothing changed.
    with pytest.raises(RuntimeError, match="0494"):
        command.downgrade(cfg, PARENT)
    assert exists(su, "report_schedules")
    run(su, "DELETE FROM report_schedule_runs")
    run(su, "DELETE FROM report_schedules")
    # So does an `approve_report_schedule` approval.
    approval = insert_approval(su, ACTION)
    with pytest.raises(RuntimeError, match="approval"):
        command.downgrade(cfg, PARENT)
    assert exists(su, "report_schedules")
    run(su, "DELETE FROM approvals WHERE id = :i", i=approval)

    command.downgrade(cfg, PARENT)
    assert not any(exists(su, t) for t in TABLES)
    assert action_checks(su) == before
    # The always_ask policy row this migration allowed went with it.
    assert (
        scalar(su, "SELECT count(*) FROM autonomy_policies WHERE action_type = :a", a=ACTION) == 0
    )

    command.upgrade(cfg, "head")
    assert all(exists(su, t) for t in TABLES)
