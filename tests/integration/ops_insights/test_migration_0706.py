"""Migration 0706 (#708 AC8, ADR 0703): the global `ops_workspace_stats` table, its grants (the app
role may SELECT, INSERT, UPDATE, never DELETE) and a clean downgrade. Runs on its own fresh
database (one per module)."""

from __future__ import annotations

from alembic import command
from alembic.config import Config
from alembic.script import ScriptDirectory

from tests.integration.ops.test_migration_0615 import _owner, run
from tests.integration.test_migrations import ROOT, empty_db

__all__ = ["empty_db"]

_SCRIPT = ScriptDirectory(str(ROOT / "alembic")).get_revision("0706")
assert _SCRIPT is not None
_DOWN = _SCRIPT.down_revision
# One parent once dev has one head; the first one otherwise (downgrading to it unapplies 0706).
PARENT = str(_DOWN[0] if isinstance(_DOWN, tuple) else _DOWN)
TABLE = "ops_workspace_stats"


def _exists(dsn: str) -> bool:
    rows = run(
        dsn,
        "SELECT count(*) FROM information_schema.tables "
        "WHERE table_schema = 'public' AND table_name = :t",
        t=TABLE,
    )
    return rows == [(1,)]


def _privileges(dsn: str) -> dict[str, bool]:
    out = {}
    for privilege in ("SELECT", "INSERT", "UPDATE", "DELETE"):
        [(allowed,)] = run(
            dsn, "SELECT has_table_privilege('eximflow_app', :t, :p)", t=TABLE, p=privilege
        )
        out[privilege] = bool(allowed)
    return out


def test_table_and_grants(empty_db: Config) -> None:
    dsn = _owner(empty_db)
    command.upgrade(empty_db, "0706")
    assert _exists(dsn)
    assert _privileges(dsn) == {"SELECT": True, "INSERT": True, "UPDATE": True, "DELETE": False}
    columns = dict(
        run(
            dsn,
            "SELECT column_name, data_type FROM information_schema.columns WHERE table_name = :t",
            t=TABLE,
        )
    )
    assert "tenant_id" not in columns
    assert columns["workspace_id"] == "uuid"
    assert columns["day"] == "date"
    assert columns["events_by_family"] == "jsonb"
    assert columns["cost_usd_mtd"] == "numeric"
    for name in ("credits_unfunded_cycle", "credits_unfunded_day", "first_approval_at"):
        assert name in columns
    checks = " ".join(
        d
        for (d,) in run(
            dsn,
            "SELECT pg_get_constraintdef(oid) FROM pg_constraint "
            "WHERE conrelid = CAST(:t AS regclass) AND contype = 'c'",
            t=TABLE,
        )
    )
    for column in (
        "members",
        "ai_events",
        "open_credit_requests",
        "credits_used_day",
        "credits_used_cycle",
        "credits_unfunded_day",
        "credits_unfunded_cycle",
        "cost_usd_mtd",
    ):
        assert f"{column} >=" in checks, column
    [(rls,)] = run(dsn, "SELECT relrowsecurity FROM pg_class WHERE relname = :t", t=TABLE)
    assert rls is False
    # The primary key is (workspace_id, day); deleting the workspace removes its snapshots.
    [(pk,)] = run(
        dsn,
        "SELECT pg_get_constraintdef(oid) FROM pg_constraint "
        "WHERE conrelid = CAST(:t AS regclass) AND contype = 'p'",
        t=TABLE,
    )
    assert pk == "PRIMARY KEY (workspace_id, day)"
    [(fk,)] = run(
        dsn,
        "SELECT pg_get_constraintdef(oid) FROM pg_constraint "
        "WHERE conrelid = CAST(:t AS regclass) AND contype = 'f'",
        t=TABLE,
    )
    assert "REFERENCES tenants(id) ON DELETE CASCADE" in fk
    command.upgrade(empty_db, "head")


def test_downgrade(empty_db: Config) -> None:
    dsn = _owner(empty_db)
    command.upgrade(empty_db, "head")
    command.downgrade(empty_db, PARENT)
    assert not _exists(dsn)
    command.upgrade(empty_db, "head")
    assert _exists(dsn)
