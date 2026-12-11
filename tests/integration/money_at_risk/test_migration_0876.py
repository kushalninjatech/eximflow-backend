"""Migration 0876 (money at risk AI layer, #671; the ticket's reserved 0703 moved to 0876): four
nullable AI columns on `money_at_risk_items` and the CHECK `ai_rank >= 1`; the downgrade drops
them; upgrade, downgrade and upgrade again succeed. Runs on its own fresh database. Synthetic
data only."""

from __future__ import annotations

import uuid
from datetime import UTC, date, datetime
from typing import Any

import pytest
from alembic import command
from alembic.config import Config
from alembic.script import ScriptDirectory
from pydantic import SecretStr
from sqlalchemy.exc import DBAPIError

from tests.integration.alerts.test_migration_0700 import _insert, _query
from tests.integration.test_migrations import ROOT, empty_db

__all__ = ["empty_db"]

REVISION = "0876"
# The parent, read from the script so the test follows a re-chain at merge.
PARENT = str(
    ScriptDirectory.from_config(Config(str(ROOT / "alembic.ini")))
    .get_revision(REVISION)
    .down_revision
)
TABLE = "money_at_risk_items"
AI_COLUMNS = {
    "ai_rank": "integer",
    "ai_explanation": "character varying",
    "ai_run_id": "uuid",
    "ai_ranked_at": "timestamp with time zone",
}


def _columns(url: str) -> dict[str, tuple[str, str]]:
    rows = _query(
        url,
        "SELECT column_name, data_type, is_nullable FROM information_schema.columns"
        " WHERE table_name = :t",
        t=TABLE,
    )
    return {r[0]: (r[1], r[2]) for r in rows}


def _row(tenant: uuid.UUID, **values: Any) -> dict[str, Any]:
    subject = uuid.uuid4()
    return {
        "id": uuid.uuid4(),
        "tenant_id": tenant,
        "item_key": f"scrip_expiring:scrip:{subject}",
        "kind": "scrip_expiring",
        "subject_type": "scrip",
        "subject_id": subject,
        "currency": "INR",
        "first_amount": 100,
        "last_amount": 100,
        "first_seen_on": date(2026, 12, 1),
        "last_seen_on": date(2026, 12, 1),
        **values,
    }


def test_round_trip(empty_db: Config) -> None:
    dsn = empty_db.attributes["dsn"]
    assert isinstance(dsn, SecretStr)
    url = dsn.get_secret_value()

    command.upgrade(empty_db, PARENT)
    assert not set(AI_COLUMNS) & set(_columns(url))
    tenant = uuid.uuid4()
    _insert(url, "tenants", tenant, id=tenant, fiscal_year_start_month=4, status="active")
    _insert(url, TABLE, tenant, **_row(tenant))

    command.upgrade(empty_db, REVISION)
    columns = _columns(url)
    assert {c: columns[c] for c in AI_COLUMNS} == {c: (t, "YES") for c, t in AI_COLUMNS.items()}
    [(length,)] = _query(
        url,
        "SELECT character_maximum_length FROM information_schema.columns"
        " WHERE table_name = :t AND column_name = 'ai_explanation'",
        t=TABLE,
    )
    assert length == 240
    # Rows from before read null: never ranked.
    assert _query(
        url, f"SELECT ai_rank, ai_explanation, ai_run_id, ai_ranked_at FROM {TABLE}", _tenant=tenant
    ) == [(None, None, None, None)]
    ranked = {
        "ai_rank": 1,
        "ai_explanation": "Act on it first.",
        "ai_run_id": uuid.uuid4(),  # no foreign key: ai_runs is partitioned
        "ai_ranked_at": datetime(2026, 12, 9, 2, 41, tzinfo=UTC),
    }
    _insert(url, TABLE, tenant, **_row(tenant, **ranked))
    for bad in ({"ai_rank": 0}, {"ai_rank": -3}, {"ai_explanation": "x" * 241}):
        with pytest.raises(DBAPIError):
            _insert(url, TABLE, tenant, **_row(tenant, **bad))

    command.downgrade(empty_db, PARENT)
    assert not set(AI_COLUMNS) & set(_columns(url))
    assert not _query(
        url, "SELECT 1 FROM pg_constraint WHERE conname = 'ck_money_at_risk_items_ai_rank_positive'"
    )
    command.upgrade(empty_db, REVISION)
    assert set(AI_COLUMNS) <= set(_columns(url))
