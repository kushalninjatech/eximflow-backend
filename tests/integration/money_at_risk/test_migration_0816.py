"""Migration 0816 (money at risk, #661; the ticket's reserved 0702 moved to 0816): creates
`money_at_risk_items` with forced RLS, the CHECKs and the indexes; the downgrade drops it; upgrade,
downgrade and upgrade again succeed."""

from __future__ import annotations

import uuid
from datetime import date
from typing import Any

import pytest
from alembic import command
from alembic.config import Config
from alembic.script import ScriptDirectory
from pydantic import SecretStr
from sqlalchemy.exc import DBAPIError

from app.core.money_at_risk_constants import MoneyAtRiskResolution
from tests.integration.alerts.test_migration_0700 import _insert, _query
from tests.integration.test_migrations import ROOT, empty_db

__all__ = ["empty_db"]

REVISION = "0816"
PARENT = str(
    ScriptDirectory.from_config(Config(str(ROOT / "alembic.ini")))
    .get_revision(REVISION)
    .down_revision
)
TABLE = "money_at_risk_items"
KINDS_0816 = (
    "incentive_unclaimed",
    "incentive_not_credited",
    "scrip_expiring",
    "proceeds_deadline",
    "ebrc_missing",
    "forward_cover_unused",
    "lc_presentation_closing",
)


def _has_table(url: str) -> bool:
    return bool(_query(url, "SELECT 1 FROM pg_tables WHERE tablename = :t", t=TABLE))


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
    assert not _has_table(url)
    command.upgrade(empty_db, REVISION)
    assert _has_table(url)

    assert _query(
        url,
        "SELECT relrowsecurity, relforcerowsecurity FROM pg_class WHERE relname = :t",
        t=TABLE,
    ) == [(True, True)]
    assert _query(url, "SELECT policyname FROM pg_policies WHERE tablename = :t", t=TABLE) == [
        ("tenant_isolation",)
    ]
    [(unique,)] = _query(
        url, "SELECT indexdef FROM pg_indexes WHERE indexname = 'uq_money_at_risk_items_key'"
    )
    assert "UNIQUE" in unique
    assert "(tenant_id, item_key)" in unique
    [(resolved,)] = _query(
        url, "SELECT indexdef FROM pg_indexes WHERE indexname = 'ix_money_at_risk_items_resolved'"
    )
    assert "(tenant_id, resolution, resolved_on)" in resolved
    checks = {
        name: definition
        for name, definition in _query(
            url,
            "SELECT conname, pg_get_constraintdef(oid) FROM pg_constraint"
            " WHERE conrelid = CAST(:t AS regclass) AND contype = 'c'",
            t=TABLE,
        )
    }
    # 0816's own frozen kinds (#672's 0874 adds two more).
    assert all(k in checks["ck_money_at_risk_items_kind_valid"] for k in KINDS_0816)
    assert all(
        r.value in checks["ck_money_at_risk_items_resolution_valid"] for r in MoneyAtRiskResolution
    )

    tenant = uuid.uuid4()
    _insert(url, "tenants", tenant, id=tenant, fiscal_year_start_month=4, status="active")
    good = _row(tenant)
    _insert(url, TABLE, tenant, **good)
    # One row per key in a workspace.
    with pytest.raises(DBAPIError):
        _insert(url, TABLE, tenant, **{**good, "id": uuid.uuid4()})
    bad: list[dict[str, Any]] = [
        _row(tenant, kind="nope"),
        _row(tenant, currency="inr"),
        _row(tenant, last_amount=-1),
        _row(tenant, resolution="lost"),  # no resolved_on
        _row(tenant, resolution="lost", resolved_on=date(2026, 12, 2), recovered_amount=5),
        _row(tenant, resolution="gone", resolved_on=date(2026, 12, 2)),
    ]
    for row in bad:
        with pytest.raises(DBAPIError):
            _insert(url, TABLE, tenant, **row)
    _insert(
        url,
        TABLE,
        tenant,
        **_row(tenant, resolution="recovered", resolved_on=date(2026, 12, 2), recovered_amount=100),
    )
    command.downgrade(empty_db, PARENT)
    assert not _has_table(url)
    command.upgrade(empty_db, "head")
    assert _has_table(url)
