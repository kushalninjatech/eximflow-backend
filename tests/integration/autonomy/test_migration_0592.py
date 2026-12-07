"""Migration 0592 (#30, ADR 0459): `notifications.kind` gains `automation_demoted` and
`autonomy_digest`, `approvals.route_reason` gains `policy_daily_cap`, `workspace_daily_cap` and
`anomaly_hold`. It upgrades and downgrades on a database with rows that use the new values: the
notifications go, the approvals are mapped to `conditions_not_met`, and each CHECK is back to
exactly what it was."""

from __future__ import annotations

import asyncio
import json
import re
import uuid
from typing import Any

from alembic import command
from alembic.config import Config
from alembic.script import ScriptDirectory
from pydantic import SecretStr
from sqlalchemy import text
from sqlalchemy.ext.asyncio import create_async_engine

from tests.integration.test_migrations import ROOT, empty_db

__all__ = ["empty_db"]

PARENT = str(
    ScriptDirectory.from_config(Config(str(ROOT / "alembic.ini")))
    .get_revision("0592")
    .down_revision
)
TENANT = uuid.UUID("01890000-0000-7000-8000-0000000005f2")
CHECKS = {
    ("notifications", "kind"): {"automation_demoted", "autonomy_digest"},
    ("approvals", "route_reason"): {"policy_daily_cap", "workspace_daily_cap", "anomaly_hold"},
}


async def _run(dsn: str, sql: str, **params: Any) -> list[Any]:
    engine = create_async_engine(dsn)
    try:
        async with engine.begin() as conn:
            await conn.execute(text(f"SET LOCAL app.tenant_id = '{TENANT}'"))
            result = await conn.execute(text(sql), params)
            return list(result.all()) if result.returns_rows else []
    finally:
        await engine.dispose()


def run(url: str, sql: str, **params: Any) -> list[Any]:
    return asyncio.run(_run(url, sql, **params))


def _allowed(url: str, table: str, column: str) -> set[str]:
    [(definition,)] = run(
        url,
        "SELECT pg_get_constraintdef(oid) FROM pg_constraint"
        " WHERE conname = :name AND conrelid = CAST(:table AS regclass)",
        name=f"ck_{table}_{column}_valid",
        table=table,
    )
    return set(re.findall(r"'([^']+)'", str(definition)))


def _user(url: str) -> uuid.UUID:
    user = uuid.uuid4()
    run(
        url,
        "INSERT INTO users (id, email, full_name, is_active) VALUES (:u, :e, 'U', true)",
        u=user,
        e=f"{user.hex}@example.test",
    )
    return user


def _notification(url: str, user: uuid.UUID, kind: str) -> uuid.UUID:
    nid = uuid.uuid4()
    run(
        url,
        "INSERT INTO notifications (id, tenant_id, recipient_id, kind, title, dedupe_key, in_app,"
        " emailed) VALUES (:i, :t, :u, :k, 'Synthetic', :d, true, false)",
        i=nid,
        t=TENANT,
        u=user,
        k=kind,
        d=f"{kind}:{nid}",
    )
    return nid


def _approval(url: str, reason: str) -> uuid.UUID:
    aid = uuid.uuid4()
    run(
        url,
        "INSERT INTO approvals (id, tenant_id, automation, action_type, summary,"
        " recipient_contact_ids, recipient_class, first_contact, payload, reasoning, risk_flags,"
        " scan_findings, inbound_excerpts, route, route_reason, status, version)"
        " VALUES (:id, :t, 'follow_ups', 'send_reminder', 'Synthetic SI reminder',"
        " CAST('{}' AS uuid[]), 'regular_forwarder', false, CAST(:payload AS jsonb),"
        " CAST('{}' AS jsonb), CAST('{}' AS varchar[]), CAST('[]' AS jsonb),"
        " CAST('{}' AS text[]), 'require_approval', :reason, 'pending', 1)",
        id=aid,
        t=TENANT,
        payload=json.dumps({"subject": "SI", "body": "Synthetic"}),
        reason=reason,
    )
    return aid


def test_ac7_migration_0592_round_trip(empty_db: Config) -> None:
    dsn = empty_db.attributes["dsn"]
    assert isinstance(dsn, SecretStr)
    url = dsn.get_secret_value()

    command.upgrade(empty_db, PARENT)
    before = {key: _allowed(url, *key) for key in CHECKS}
    for key, added in CHECKS.items():
        assert not (before[key] & added), key
    user = _user(url)
    kept_note = _notification(url, user, "task_assigned")
    kept_approval = _approval(url, "no_policy")

    command.upgrade(empty_db, "0592")
    for key, added in CHECKS.items():
        assert _allowed(url, *key) == before[key] | added, key
    # The new values are accepted.
    digest = _notification(url, user, "autonomy_digest")
    demoted = _notification(url, user, "automation_demoted")
    held = _approval(url, "anomaly_hold")
    capped = _approval(url, "workspace_daily_cap")

    command.downgrade(empty_db, PARENT)
    for key in CHECKS:
        assert _allowed(url, *key) == before[key], key
    notes = {r[0] for r in run(url, "SELECT id FROM notifications")}
    assert kept_note in notes
    assert not ({digest, demoted} & notes)
    reasons = dict(run(url, "SELECT id, route_reason FROM approvals"))
    assert reasons[kept_approval] == "no_policy"
    assert reasons[held] == reasons[capped] == "conditions_not_met"

    command.upgrade(empty_db, "head")
    for key, added in CHECKS.items():
        assert added <= _allowed(url, *key), key
