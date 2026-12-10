"""Migration 0732 (#647, ADR 0720): the checklist findings table under forced RLS and
`customs_checklists.compared_at`; the downgrade drops both and the upgrade runs again. Runs on its
own fresh database."""

from __future__ import annotations

import asyncio
from typing import Any

from alembic import command
from alembic.config import Config
from alembic.script import ScriptDirectory
from pydantic import SecretStr
from sqlalchemy import text
from sqlalchemy.ext.asyncio import create_async_engine

from tests.integration.test_migrations import ROOT, empty_db

__all__ = ["empty_db"]

# The migration's parent, read from the script so the test follows a re-chain at merge.
_SCRIPT = ScriptDirectory(str(ROOT / "alembic")).get_revision("0732")
assert _SCRIPT is not None
PARENT = str(_SCRIPT.down_revision)
TABLE = "customs_checklist_findings"


async def _run(dsn: str, sql: str, params: dict[str, Any]) -> list[Any]:
    engine = create_async_engine(dsn)
    try:
        async with engine.begin() as conn:
            return list((await conn.execute(text(sql), params)).all())
    finally:
        await engine.dispose()


def run(dsn: str, sql: str, **params: Any) -> list[Any]:
    return asyncio.run(_run(dsn, sql, params))


def _owner(cfg: Config) -> str:
    dsn = cfg.attributes["dsn"]
    assert isinstance(dsn, SecretStr)
    return dsn.get_secret_value()


def _columns(dsn: str, table: str) -> set[str]:
    rows = run(
        dsn, "SELECT column_name FROM information_schema.columns WHERE table_name = :t", t=table
    )
    return {r[0] for r in rows}


def _rls(dsn: str) -> list[tuple[bool, bool]]:
    rows = run(
        dsn,
        "SELECT relrowsecurity, relforcerowsecurity FROM pg_class WHERE relname = :t",
        t=TABLE,
    )
    return [(bool(a), bool(b)) for a, b in rows]


def _constraints(dsn: str) -> set[str]:
    rows = run(
        dsn,
        "SELECT conname FROM pg_constraint WHERE conrelid = CAST(:t AS regclass)",
        t=TABLE,
    )
    return {r[0] for r in rows}


def test_round_trip(empty_db: Config) -> None:
    dsn = _owner(empty_db)
    command.upgrade(empty_db, PARENT)
    assert _rls(dsn) == []
    assert "compared_at" not in _columns(dsn, "customs_checklists")

    command.upgrade(empty_db, "0732")
    assert _rls(dsn) == [(True, True)]
    assert "compared_at" in _columns(dsn, "customs_checklists")
    assert {
        "checklist_id",
        "field_key",
        "row_ref",
        "result",
        "rule",
        "checklist_value",
        "our_value",
        "our_source",
        "document_field_id",
        "checklist_confirmed",
        "round_status",
        "decision",
        "decision_note",
        "decided_by",
        "decided_at",
        "tenant_id",
        "version",
    } <= _columns(dsn, TABLE)
    assert {
        "ck_customs_checklist_findings_result_valid",
        "ck_customs_checklist_findings_round_status_valid",
        "ck_customs_checklist_findings_decision_valid",
        "ck_customs_checklist_findings_decided_has_time",
        "ck_customs_checklist_findings_decision_decidable",
        "uq_customs_checklist_findings_checklist_id",
    } <= _constraints(dsn)
    [(policy,)] = run(dsn, "SELECT count(*) FROM pg_policies WHERE tablename = :t", t=TABLE)
    assert policy == 1

    command.downgrade(empty_db, PARENT)
    assert _rls(dsn) == []
    assert "compared_at" not in _columns(dsn, "customs_checklists")

    command.upgrade(empty_db, "0732")
    assert _rls(dsn) == [(True, True)]
