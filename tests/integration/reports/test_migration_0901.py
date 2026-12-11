"""Migration 0901 (#281, ADR 0393 "Runs"): `report_schedule_runs.scheduled_for` and the partial
unique index on `(schedule_id, scheduled_for) WHERE trigger = 'schedule'` arrive on upgrade
(one scheduled run per slot; manual runs are not limited by it) and are gone after the
downgrade. Runs on its own fresh database (never the shared one); rows are seeded as the
superuser."""

from __future__ import annotations

import asyncio
import json
import uuid
from collections.abc import Iterator
from datetime import UTC, datetime

import pytest
from alembic import command
from alembic.config import Config
from alembic.script import ScriptDirectory
from pydantic import SecretStr
from sqlalchemy.exc import IntegrityError

from app.core.config import Settings
from tests.integration.lc.test_migration_0498 import run, scalar
from tests.integration.test_migrations import ROOT, _admin, _with_db

PARENT = str(
    ScriptDirectory.from_config(Config(str(ROOT / "alembic.ini")))
    .get_revision("0901")
    .down_revision
)
TENANT = uuid.uuid4()
INDEX = "ux_report_schedule_runs_slot"
SLOT = datetime(2026, 12, 4, 3, 30, tzinfo=UTC)


@pytest.fixture(scope="module")
def db(stack_settings: Settings) -> Iterator[tuple[Config, str]]:
    name = f"mig0901_{uuid.uuid4().hex[:8]}"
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


def has_column(dsn: str) -> bool:
    return bool(
        scalar(
            dsn,
            "SELECT count(*) FROM information_schema.columns WHERE table_name ="
            " 'report_schedule_runs' AND column_name = 'scheduled_for'",
        )
    )


def index_def(dsn: str) -> str | None:
    rows = run(dsn, "SELECT indexdef FROM pg_indexes WHERE indexname = :i", i=INDEX)
    return str(rows[0][0]) if rows else None


def insert_schedule(dsn: str) -> uuid.UUID:
    sid = uuid.uuid4()
    run(
        dsn,
        "INSERT INTO report_schedules (id, tenant_id, name, target, cadence, format, recipients,"
        " status, created_by, version) VALUES (:id, :t, 'Daily book', CAST(:target AS jsonb),"
        " CAST(:cadence AS jsonb), 'xlsx', CAST('[]' AS jsonb), 'active', :by, 1)",
        id=sid,
        t=TENANT,
        by=uuid.uuid4(),
        target=json.dumps({"kind": "report", "report_key": "order-book"}),
        cadence=json.dumps({"frequency": "daily", "time": "09:00", "timezone": "UTC"}),
    )
    return sid


def insert_run(dsn: str, schedule: uuid.UUID, trigger: str) -> None:
    run(
        dsn,
        "INSERT INTO report_schedule_runs (id, tenant_id, schedule_id, ran_at, status,"
        " recipient_count, trigger, scheduled_for) VALUES (gen_random_uuid(), :t, :s, now(),"
        " 'sent', 1, :trigger, CAST(:slot AS timestamptz))",
        t=TENANT,
        s=schedule,
        trigger=trigger,
        slot=SLOT,
    )


def test_migration_0901_round_trip(db: tuple[Config, str]) -> None:
    cfg, su = db
    command.upgrade(cfg, PARENT)
    assert not has_column(su)
    assert index_def(su) is None

    command.upgrade(cfg, "0901")
    assert has_column(su)
    definition = index_def(su)
    assert definition is not None
    assert "UNIQUE" in definition
    assert "(schedule_id, scheduled_for)" in definition
    assert "WHERE ((trigger)::text = 'schedule'::text)" in definition
    schedule = insert_schedule(su)
    insert_run(su, schedule, "schedule")
    with pytest.raises(IntegrityError, match=INDEX):
        insert_run(su, schedule, "schedule")
    # Manual runs carry no slot rule.
    insert_run(su, schedule, "manual")
    insert_run(su, schedule, "manual")

    command.downgrade(cfg, PARENT)
    assert not has_column(su)
    assert index_def(su) is None
    assert scalar(su, "SELECT count(*) FROM report_schedule_runs") == 3

    command.upgrade(cfg, "head")
    assert has_column(su)
    assert index_def(su) is not None
