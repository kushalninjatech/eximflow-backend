"""Migration 0886 (#885): the `alert_states.kind` CHECK gains `proceeds_caution_risk`, read from
the catalog and extended; the downgrade deletes rows of the kind and shrinks the CHECK, keeping
values other migrations added. Runs on its own database (`empty_db`)."""

from __future__ import annotations

import re
import uuid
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

pytestmark = pytest.mark.integration

PARENT = str(
    ScriptDirectory.from_config(Config(str(ROOT / "alembic.ini")))
    .get_revision("0886")
    .down_revision
)
KIND = "proceeds_caution_risk"
TABLE = "alert_states"
CHECK = "ck_alert_states_kind_valid"


def _allowed(url: str) -> set[str]:
    [(definition,)] = _query(
        url, "SELECT pg_get_constraintdef(oid) FROM pg_constraint WHERE conname = :c", c=CHECK
    )
    return set(re.findall(r"'([^']+)'", str(definition)))


def _set_kinds(url: str, values: list[str]) -> None:
    allowed = ", ".join(f"'{v}'" for v in values)
    _query(url, f"ALTER TABLE {TABLE} DROP CONSTRAINT {CHECK}")
    _query(url, f"ALTER TABLE {TABLE} ADD CONSTRAINT {CHECK} CHECK (kind IN ({allowed}))")


def _row(tenant: uuid.UUID, kind: str) -> dict[str, Any]:
    subject = uuid.uuid4()
    return {
        "id": uuid.uuid4(),
        "tenant_id": tenant,
        "alert_key": f"{kind}:customs_declaration:{subject}",
        "kind": kind,
        "subject_type": "customs_declaration",
        "subject_id": subject,
    }


def test_upgrade_downgrade(empty_db: Config) -> None:
    dsn = empty_db.attributes["dsn"]
    assert isinstance(dsn, SecretStr)
    url = dsn.get_secret_value()

    command.upgrade(empty_db, PARENT)
    before = _allowed(url)
    assert KIND not in before
    assert "proceeds_deadline_near" in before
    tenant = uuid.uuid4()  # alert_states.tenant_id has no FK: no tenant row needed
    # The CHECK refuses the kind before 0886.
    with pytest.raises(DBAPIError):
        _insert(url, TABLE, tenant, **_row(tenant, KIND))

    command.upgrade(empty_db, "0886")
    assert _allowed(url) == before | {KIND}
    kept = _row(tenant, "proceeds_deadline_near")
    gone = _row(tenant, KIND)
    _insert(url, TABLE, tenant, **kept)
    _insert(url, TABLE, tenant, **gone)
    # Forced row-level security is still on.
    assert _query(url, "SELECT relforcerowsecurity FROM pg_class WHERE relname = :t", t=TABLE) == [
        (True,)
    ]

    # A value another migration adds after 0886 must survive the downgrade's shrink.
    dummy = "zz_later_kind"
    _set_kinds(url, [*sorted(_allowed(url)), dummy])

    command.downgrade(empty_db, PARENT)
    assert _allowed(url) == before | {dummy}
    rows = _query(url, f"SELECT id FROM {TABLE} ORDER BY kind", _tenant=tenant)
    assert [r[0] for r in rows] == [kept["id"]]
    assert _query(url, "SELECT relforcerowsecurity FROM pg_class WHERE relname = :t", t=TABLE) == [
        (True,)
    ]
    _set_kinds(url, sorted(before))

    command.upgrade(empty_db, "head")
    assert KIND in _allowed(url)
