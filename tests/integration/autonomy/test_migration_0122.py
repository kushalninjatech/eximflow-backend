"""AC6: migration 0122 upgrades and downgrades on a database with data (ADR 0213).

It extends `approvals.route_reason` from the live CHECK (a value another branch added from the
same parent survives), removes exactly its own values on downgrade (mapping the rows only they
allow), lowers every policy raised before gates (gate reset), and creates `ai_workspace_settings`
with forced RLS. Older rows survive the round trip."""

from __future__ import annotations

import asyncio
import json
import re
import uuid
from typing import Any

from alembic import command
from alembic.config import Config
from pydantic import SecretStr
from sqlalchemy import text
from sqlalchemy.ext.asyncio import create_async_engine

from tests.integration.test_migrations import empty_db

__all__ = ["empty_db"]

PARENT = "0461"
TENANT = uuid.UUID("01890000-0000-7000-8000-0000000000aa")
ADDED = {"untrusted_trigger", "ai_free_text", "no_gate"}
APPROVAL_COLUMNS = {"trigger_provenance", "content_provenance", "reject_reason_code", "decided_via"}
POLICY_COLUMNS = {"max_auto_per_day", "demoted_at", "demoted_reason"}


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


def _values(url: str, table: str, column: str) -> set[str]:
    [(definition,)] = run(
        url,
        "SELECT pg_get_constraintdef(oid) FROM pg_constraint"
        " WHERE conname = :n AND conrelid = CAST(:t AS regclass)",
        n=f"ck_{table}_{column}_valid",
        t=table,
    )
    return set(re.findall(r"'([^']+)'", str(definition)))


def _columns(url: str, table: str) -> set[str]:
    rows = run(
        url, "SELECT column_name FROM information_schema.columns WHERE table_name = :t", t=table
    )
    return {r[0] for r in rows}


def _widen(url: str, extra: str) -> None:
    """What another branch from the same parent does: add its own route reason."""
    allowed = ", ".join(
        f"'{v}'" for v in sorted(_values(url, "approvals", "route_reason") | {extra})
    )
    run(url, "ALTER TABLE approvals DROP CONSTRAINT ck_approvals_route_reason_valid")
    run(
        url,
        "ALTER TABLE approvals ADD CONSTRAINT ck_approvals_route_reason_valid"
        f" CHECK (route_reason IN ({allowed}))",
    )


def _policy(url: str, level: str, cls: str) -> uuid.UUID:
    pid = uuid.uuid4()
    run(
        url,
        "INSERT INTO autonomy_policies (id, tenant_id, automation, action_type, recipient_class,"
        " level, conditions, consecutive_approved_as_is, approved_as_is_total, edited_total,"
        " rejected_total, version) VALUES (:id, :t, 'follow_ups', 'send_reminder', :cls, :level,"
        " CAST('{}' AS jsonb), 0, 0, 0, 0, 1)",
        id=pid,
        t=TENANT,
        cls=cls,
        level=level,
    )
    return pid


def _approval(url: str, reason: str, **extra: str) -> uuid.UUID:
    aid = uuid.uuid4()
    cols = "".join(f", {k}" for k in extra)
    vals = "".join(f", :{k}" for k in extra)
    run(
        url,
        "INSERT INTO approvals (id, tenant_id, automation, action_type, summary,"
        " recipient_contact_ids, recipient_class, first_contact, payload, reasoning, risk_flags,"
        " scan_findings, inbound_excerpts, route, route_reason, status, version" + cols + ")"
        " VALUES (:id, :t, 'follow_ups', 'send_reminder', 'Synthetic SI reminder',"
        " CAST('{}' AS uuid[]), 'regular_forwarder', false, CAST(:payload AS jsonb),"
        " CAST('{}' AS jsonb), CAST('{}' AS varchar[]), CAST('[]' AS jsonb),"
        " CAST('{}' AS text[]), 'require_approval', :reason, 'pending', 1" + vals + ")",
        id=aid,
        t=TENANT,
        payload=json.dumps({"subject": "SI", "body": "Synthetic"}),
        reason=reason,
        **extra,
    )
    return aid


def test_ac6_round_trip_with_data(empty_db: Config) -> None:
    dsn = empty_db.attributes["dsn"]
    assert isinstance(dsn, SecretStr)
    url = dsn.get_secret_value()
    command.upgrade(empty_db, PARENT)
    _widen(url, "some_other_branch")
    before = _values(url, "approvals", "route_reason")
    raised = _policy(url, "act_then_tell", "regular_forwarder")
    asking = _policy(url, "always_ask", "supplier")
    old = _approval(url, "no_policy")

    command.upgrade(empty_db, "0122")
    assert _values(url, "approvals", "route_reason") == before | ADDED
    assert _columns(url, "approvals") >= APPROVAL_COLUMNS
    assert _columns(url, "autonomy_policies") >= POLICY_COLUMNS
    # Gate reset: the level raised before gates existed is lowered, with the reason.
    levels = {
        r[0]: (r[1], r[2], r[3] is not None)
        for r in run(url, "SELECT id, level, demoted_reason, demoted_at FROM autonomy_policies")
    }
    assert levels == {
        raised: ("always_ask", "gate_reset", True),
        asking: ("always_ask", None, False),
    }
    # The new table: forced RLS, one row per tenant, the contract's defaults.
    [(enabled, forced)] = run(
        url,
        "SELECT relrowsecurity, relforcerowsecurity FROM pg_class"
        " WHERE relname = 'ai_workspace_settings'",
    )
    assert (enabled, forced) == (True, True)
    run(
        url,
        "INSERT INTO ai_workspace_settings (id, tenant_id, version) VALUES (:id, :t, 1)",
        id=uuid.uuid4(),
        t=TENANT,
    )
    [settings] = run(
        url,
        "SELECT daily_auto_cap, anomaly_hold, digest, desk_case_budget_usd"
        " FROM ai_workspace_settings",
    )
    assert tuple(settings) == (100, True, "daily", 5)
    new = _approval(
        url,
        "untrusted_trigger",
        trigger_provenance="ai_untrusted_input",
        content_provenance="template",
        reject_reason_code="wrong_fact",
        decided_via="web",
    )
    other = _approval(url, "some_other_branch")

    command.downgrade(empty_db, PARENT)
    assert _values(url, "approvals", "route_reason") == before
    assert not APPROVAL_COLUMNS & _columns(url, "approvals")
    assert not POLICY_COLUMNS & _columns(url, "autonomy_policies")
    [(exists,)] = run(url, "SELECT to_regclass('ai_workspace_settings') IS NOT NULL")
    assert not exists
    reasons = dict(run(url, "SELECT id, route_reason FROM approvals"))
    # Every row survives; only the values 0122 added are mapped to the nearest older reason.
    assert reasons == {old: "no_policy", new: "risk_flags", other: "some_other_branch"}
    command.upgrade(empty_db, "head")


def test_ac6_the_checks_refuse_unknown_values(empty_db: Config) -> None:
    import pytest
    from sqlalchemy.exc import IntegrityError

    dsn = empty_db.attributes["dsn"]
    assert isinstance(dsn, SecretStr)
    url = dsn.get_secret_value()
    command.upgrade(empty_db, "head")
    for column, value in (
        ("trigger_provenance", "rumour"),
        ("content_provenance", "free_text"),
        ("reject_reason_code", "meh"),
        ("decided_via", "fax"),
    ):
        with pytest.raises(IntegrityError):
            _approval(url, "no_policy", **{column: value})
    with pytest.raises(IntegrityError):
        run(
            url,
            "INSERT INTO ai_workspace_settings (id, tenant_id, version, daily_auto_cap)"
            " VALUES (:id, :t, 1, 1001)",
            id=uuid.uuid4(),
            t=TENANT,
        )
