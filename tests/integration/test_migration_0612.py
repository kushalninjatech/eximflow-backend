"""Migration 0612 (#138, ADR 0268): the AG4 wave base. CHECKs widen from their live values
(`external_agents`, the two never-automatic actions, channel `a2a`), both never-automatic lists
gain the actions, five tenant tables arrive under forced RLS, and the downgrade refuses while
history uses an added value, otherwise removing only what this migration added. Runs on its own
fresh database (one per module): the tests run in file order and leave it at head."""

from __future__ import annotations

import asyncio
import json
import re
import uuid
from decimal import Decimal
from typing import Any

import pytest
from alembic import command
from alembic.config import Config
from alembic.script import ScriptDirectory
from pydantic import SecretStr
from sqlalchemy import text
from sqlalchemy.exc import DBAPIError
from sqlalchemy.ext.asyncio import create_async_engine

from app.core.approval_constants import (
    ActionType,
    ApprovalRoute,
    AutomationKey,
    AutonomyLevel,
    RecipientClass,
    RiskFlag,
    RouteReason,
)
from app.core.autonomy import ActionView, PolicyView, RecipientView, decide_route
from app.core.provenance import ContentProvenance, Provenance
from tests.integration.test_migrations import ROOT, empty_db

__all__ = ["empty_db"]

# The migration's parent, read from the script so the test follows a re-chain at merge.
_SCRIPT = ScriptDirectory(str(ROOT / "alembic")).get_revision("0612")
assert _SCRIPT is not None
PARENT = str(_SCRIPT.down_revision)
TENANT_A = uuid.UUID("01890000-0000-7000-8000-0000000612aa")
TENANT_B = uuid.UUID("01890000-0000-7000-8000-0000000612bb")
TENANT_C = uuid.UUID("01890000-0000-7000-8000-0000000612cc")
TENANT_D = uuid.UUID("01890000-0000-7000-8000-0000000612dd")
TENANT_E = uuid.UUID("01890000-0000-7000-8000-0000000612ee")
ACTIONS = ("submit_booking_request", "verify_agent_endpoint")
# (table, column) -> the values 0612 adds.
ADDED: dict[tuple[str, str], set[str]] = {
    ("ai_feature_settings", "feature"): {"external_agents"},
    ("approvals", "automation"): {"external_agents"},
    ("autonomy_policies", "automation"): {"external_agents"},
    ("approvals", "action_type"): set(ACTIONS),
    ("autonomy_policies", "action_type"): set(ACTIONS),
    ("message_threads", "channel"): {"a2a"},
    ("messages", "channel"): {"a2a"},
    ("approvals", "channel"): {"a2a"},
}
NULLABLE = {("approvals", "channel")}
NEVER = {
    "approvals": "ck_approvals_auto_only_when_allowed",
    "autonomy_policies": "ck_autonomy_policies_never_automatic",
}
TENANT_TABLES = (
    "mcp_client_grants",
    "partner_connections",
    "party_agent_endpoints",
    "a2a_tasks",
    "external_call_logs",
)
OTHER = "some_other_branch"
HASH = "ab" * 32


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


def _definition(dsn: str, table: str, name: str) -> str:
    [(definition,)] = run(
        dsn,
        "SELECT pg_get_constraintdef(oid) FROM pg_constraint"
        " WHERE conname = :n AND conrelid = CAST(:t AS regclass)",
        n=name,
        t=table,
    )
    return str(definition)


def _values(dsn: str, table: str, column: str) -> set[str]:
    return set(re.findall(r"'([^']+)'", _definition(dsn, table, f"ck_{table}_{column}_valid")))


def _all_values(dsn: str) -> dict[tuple[str, str], set[str]]:
    return {key: _values(dsn, *key) for key in ADDED}


def _never(dsn: str, table: str) -> set[str]:
    definition = _definition(dsn, table, NEVER[table])
    part = definition.split("action_type", 1)[1].split("recipient_class", 1)[0]
    return set(re.findall(r"'([^']+)'", part))


def _widen(dsn: str, table: str, column: str, extra: str) -> None:
    """What another branch from the same parent does: add its own value."""
    name = f"ck_{table}_{column}_valid"
    allowed = ", ".join(f"'{v}'" for v in sorted(_values(dsn, table, column) | {extra}))
    expression = f"{column} IN ({allowed})"
    if (table, column) in NULLABLE:
        expression = f"{column} IS NULL OR {expression}"
    run(dsn, f"ALTER TABLE {table} DROP CONSTRAINT {name}")
    run(dsn, f"ALTER TABLE {table} ADD CONSTRAINT {name} CHECK ({expression})")


def _widen_never(dsn: str, table: str, extra: str) -> None:
    """Another branch's never-automatic action: added to the live list, the rest kept as is."""
    name = NEVER[table]
    definition = _definition(dsn, table, name)
    assert definition.startswith("CHECK (")
    body = definition[len("CHECK (") : -1]
    patched = body.replace("ARRAY[", f"ARRAY['{extra}'::character varying, ", 1)
    run(dsn, f"ALTER TABLE {table} DROP CONSTRAINT {name}")
    run(dsn, f"ALTER TABLE {table} ADD CONSTRAINT {name} CHECK ({patched})")


def _tables(dsn: str) -> set[str]:
    rows = run(
        dsn,
        "SELECT tablename FROM pg_tables WHERE tablename = ANY(:names)",
        names=list(TENANT_TABLES),
    )
    return {r[0] for r in rows}


def _rls(dsn: str, table: str) -> tuple[bool, bool]:
    [(enabled, forced)] = run(
        dsn,
        "SELECT relrowsecurity, relforcerowsecurity FROM pg_class WHERE relname = :t",
        t=table,
    )
    return bool(enabled), bool(forced)


def _count(dsn: str, sql: str, tenant: uuid.UUID = TENANT_A) -> int:
    [(n,)] = run(dsn, sql, tenant)
    return int(n)


def _approval(
    dsn: str,
    tenant: uuid.UUID,
    *,
    automation: str = "manual",
    action: str = "send_message",
    channel: str | None = "email",
    policy: uuid.UUID | None = None,
) -> uuid.UUID:
    aid = uuid.uuid4()
    run(
        dsn,
        "INSERT INTO approvals (id, tenant_id, automation, action_type, summary, channel,"
        " recipient_contact_ids, recipient_class, first_contact, payload, reasoning, risk_flags,"
        " scan_findings, inbound_excerpts, route, route_reason, status, version,"
        " autonomy_policy_id)"
        " VALUES (:id, :t, :a, :act, 'Synthetic follow-up', :ch,"
        " CAST('{}' AS uuid[]), 'customer', false, CAST(:payload AS jsonb),"
        " CAST('{}' AS jsonb), CAST('{}' AS varchar[]), CAST('[]' AS jsonb),"
        " CAST('{}' AS text[]), 'require_approval', 'no_policy', 'pending', 1, :p)",
        tenant,
        id=aid,
        t=tenant,
        a=automation,
        act=action,
        ch=channel,
        p=policy,
        payload=json.dumps({"subject": "Hello", "body": "Synthetic"}),
    )
    return aid


def _policy(
    dsn: str,
    tenant: uuid.UUID,
    *,
    automation: str = "follow_ups",
    action: str = "send_reminder",
    level: str = "always_ask",
    cls: str = "customer",
) -> uuid.UUID:
    pid = uuid.uuid4()
    run(
        dsn,
        "INSERT INTO autonomy_policies (id, tenant_id, automation, action_type, recipient_class,"
        " level, conditions, consecutive_approved_as_is, approved_as_is_total, edited_total,"
        " rejected_total, version) VALUES (:id, :t, :a, :act, :cls, :lvl,"
        " CAST('{}' AS jsonb), 0, 0, 0, 0, 1)",
        tenant,
        id=pid,
        t=tenant,
        a=automation,
        act=action,
        cls=cls,
        lvl=level,
    )
    return pid


def _thread(dsn: str, tenant: uuid.UUID, channel: str = "email") -> uuid.UUID:
    tid = uuid.uuid4()
    run(
        dsn,
        "INSERT INTO message_threads (id, tenant_id, channel, provider, participants,"
        " link_status, risk_flags, risk_details, held, candidate_refs, message_count)"
        " VALUES (:id, :t, :ch, :prov, ARRAY['buyer@example.test']::varchar[],"
        " 'needs_linking', CAST('{}' AS varchar[]), CAST('{}' AS jsonb), false,"
        " CAST('[]' AS jsonb), 0)",
        tenant,
        id=tid,
        t=tenant,
        ch=channel,
        prov="gmail" if channel == "email" else "whatsapp",
    )
    return tid


def _message(dsn: str, tenant: uuid.UUID, thread: uuid.UUID, channel: str) -> None:
    run(
        dsn,
        "INSERT INTO messages (id, tenant_id, thread_id, channel, provider, direction,"
        " provider_message_id, to_addresses, cc_addresses, preview, is_forwarded, headers,"
        " risk_flags, attachment_count)"
        " VALUES (gen_random_uuid(), :t, :th, :ch, 'whatsapp', 'inbound', :pm,"
        " ARRAY[]::varchar[], ARRAY[]::varchar[], 'Synthetic', false, CAST('{}' AS jsonb),"
        " CAST('{}' AS varchar[]), 0)",
        tenant,
        t=tenant,
        th=thread,
        ch=channel,
        pm=uuid.uuid4().hex,
    )


def _workspace(dsn: str, tenant: uuid.UUID) -> dict[str, uuid.UUID]:
    """A synthetic tenant with a user, their membership, a party, a pending approval and a
    message thread: the parents the new tables point at. Works at the parent and at head."""
    ids = {k: uuid.uuid4() for k in ("user", "membership", "party")}
    run(
        dsn,
        "INSERT INTO tenants (id, name, slug, status, home_cell, country, base_currency,"
        " timezone, locale, fiscal_year_start_month, trade_roles, signatories) VALUES"
        " (:t, 'syn-hk', :slug, 'active', 'it-1', 'HK', 'HKD', 'UTC', 'en', 1,"
        " ARRAY['trader'], CAST('[]' AS jsonb)) ON CONFLICT (id) DO NOTHING",
        tenant,
        t=tenant,
        slug=f"syn-hk-{tenant.hex[-6:]}-{uuid.uuid4().hex[:4]}",
    )
    run(
        dsn,
        "INSERT INTO users (id, email, full_name, is_active) VALUES (:u, :e, 'Synthetic', true)",
        tenant,
        u=ids["user"],
        e=f"owner-{ids['user'].hex[:8]}@example.test",
    )
    run(
        dsn,
        "INSERT INTO memberships (id, tenant_id, user_id, role, status)"
        " VALUES (:id, :t, :u, 'owner', 'active')",
        tenant,
        id=ids["membership"],
        t=tenant,
        u=ids["user"],
    )
    run(
        dsn,
        "INSERT INTO parties (id, tenant_id, legal_name, roles, country, tax_ids, email_domains,"
        " is_active, version) VALUES (:id, :t, 'Synthetic Forwarder Ltd',"
        " ARRAY['freight_forwarder'], 'HK', CAST('[]' AS jsonb), ARRAY[]::varchar[], true, 1)",
        tenant,
        id=ids["party"],
        t=tenant,
    )
    ids["approval"] = _approval(dsn, tenant)
    ids["thread"] = _thread(dsn, tenant)
    return ids


# One valid insert per tenant table; `:t` is the tenant, the other ids come from `_workspace`.
INSERTS: dict[str, str] = {
    "mcp_client_grants": (
        "INSERT INTO mcp_client_grants (id, tenant_id, membership_id, client_id, client_name,"
        " scopes) VALUES (gen_random_uuid(), :t, :membership, :client, 'Synthetic desktop AI',"
        " ARRAY['mcp:read', 'mcp:draft']::varchar[])"
    ),
    "partner_connections": (
        "INSERT INTO partner_connections (id, tenant_id, party_id, kind, name, base_url, auth_ref,"
        " tools) VALUES (gen_random_uuid(), :t, :party, 'mcp', 'Forwarder tools', :base,"
        " 'secret/partner/1', CAST(:tools AS jsonb))"
    ),
    "party_agent_endpoints": (
        "INSERT INTO party_agent_endpoints (id, tenant_id, party_id, url, skills)"
        " VALUES (:endpoint, :t, :party, :url, ARRAY['shipment_status']::varchar[])"
    ),
    "a2a_tasks": (
        "INSERT INTO a2a_tasks (id, tenant_id, endpoint_id, remote_task_id, direction, state,"
        " thread_id, payload_hash) VALUES (gen_random_uuid(), :t, :endpoint, :remote, 'inbound',"
        " 'submitted', :thread, :hash)"
    ),
    "external_call_logs": (
        "INSERT INTO external_call_logs (id, tenant_id, connector_type, connector_id, tool,"
        " status, latency_ms) VALUES (gen_random_uuid(), :t, 'a2a', :endpoint, 'shipment_status',"
        " 'ok', 120)"
    ),
}


def _params(tenant: uuid.UUID, ids: dict[str, uuid.UUID], endpoint: uuid.UUID) -> dict[str, Any]:
    suffix = uuid.uuid4().hex[:8]
    return {
        "t": tenant,
        "membership": ids["membership"],
        "party": ids["party"],
        "thread": ids["thread"],
        "endpoint": endpoint,
        "client": f"client-{suffix}",
        "base": f"https://mcp-{suffix}.forwarder.example/mcp",
        "url": f"https://a2a-{suffix}.forwarder.example/a2a",
        "remote": f"task-{suffix}",
        "hash": HASH,
        "tools": json.dumps([{"name": "track", "schema_hash": HASH, "state": "approved"}]),
    }


def _rows(dsn: str, tenant: uuid.UUID, ids: dict[str, uuid.UUID]) -> dict[str, Any]:
    """One row in every new table (the task linked to its endpoint); returns the params."""
    params = _params(tenant, ids, uuid.uuid4())
    for table in TENANT_TABLES:
        run(dsn, INSERTS[table], tenant, **params)
    return params


# ---------------------------------------------------------------- AC1 migration


def test_ac1_round_trip_with_data(empty_db: Config) -> None:
    dsn = _owner(empty_db)
    command.upgrade(empty_db, PARENT)
    ids = _workspace(dsn, TENANT_A)
    _policy(dsn, TENANT_A)
    before = _all_values(dsn)
    never_before = {t: _never(dsn, t) for t in NEVER}
    for key, added in ADDED.items():
        assert not (before[key] & added), key
    assert _tables(dsn) == set()

    command.upgrade(empty_db, "0612")
    assert _all_values(dsn) == {k: before[k] | ADDED[k] for k in ADDED}
    for table in NEVER:
        assert _never(dsn, table) == never_before[table] | set(ACTIONS), table
    # The approvals channel CHECK keeps its NULL form; existing rows are untouched.
    assert "channel IS NULL" in _definition(dsn, "approvals", "ck_approvals_channel_valid")
    assert _tables(dsn) == set(TENANT_TABLES)
    for table in TENANT_TABLES:
        assert _rls(dsn, table) == (True, True), table

    params = _rows(dsn, TENANT_A, ids)
    run(
        dsn,
        "INSERT INTO ai_feature_settings (id, tenant_id, feature, enabled)"
        " VALUES (gen_random_uuid(), :t, 'external_agents', false)",
        t=TENANT_A,
    )
    _policy(dsn, TENANT_A, automation="external_agents", action="send_message")
    _policy(dsn, TENANT_A, automation="logistics_desk", action="submit_booking_request")
    for table in TENANT_TABLES:
        assert _count(dsn, f"SELECT count(*) FROM {table}") == 1, table
    [(status, version, profile, skills)] = run(
        dsn, "SELECT status, version, disclosure_profile, skills FROM party_agent_endpoints"
    )
    assert (status, version, profile, skills) == ("pending", 1, {}, ["shipment_status"])
    [(connection_status, tools)] = run(dsn, "SELECT status, tools FROM partner_connections")
    assert connection_status == "pending"
    assert tools == json.loads(params["tools"])
    [(task_thread,)] = run(dsn, "SELECT thread_id FROM a2a_tasks")
    assert task_thread == ids["thread"]

    command.downgrade(empty_db, PARENT)
    assert _tables(dsn) == set()
    assert _all_values(dsn) == before
    for table in NEVER:
        assert _never(dsn, table) == never_before[table], table
    assert _count(dsn, "SELECT count(*) FROM ai_feature_settings") == 0
    # The settings rows using the added values went; the others stayed.
    assert [
        tuple(r) for r in run(dsn, "SELECT automation, action_type FROM autonomy_policies")
    ] == [("follow_ups", "send_reminder")]
    for table in ("approvals", "message_threads", "parties", "memberships"):
        assert _count(dsn, f"SELECT count(*) FROM {table}") == 1, table

    command.upgrade(empty_db, "head")
    assert _tables(dsn) == set(TENANT_TABLES)
    for key, values in _all_values(dsn).items():
        assert values >= before[key] | ADDED[key], key


def test_ac1_live_values_kept(empty_db: Config) -> None:
    dsn = _owner(empty_db)
    command.downgrade(empty_db, PARENT)
    for table, column in ADDED:
        _widen(dsn, table, column, OTHER)
    for table in NEVER:
        _widen_never(dsn, table, OTHER)
    before = _all_values(dsn)
    never_before = {t: _never(dsn, t) for t in NEVER}
    for key in ADDED:
        assert OTHER in before[key], key
    for table in NEVER:
        assert OTHER in never_before[table], table

    command.upgrade(empty_db, "0612")
    for key, values in _all_values(dsn).items():
        assert values == before[key] | ADDED[key], key
    for table in NEVER:
        assert _never(dsn, table) == never_before[table] | set(ACTIONS), table

    command.downgrade(empty_db, PARENT)
    assert _all_values(dsn) == before
    for table in NEVER:
        assert _never(dsn, table) == never_before[table], table

    command.upgrade(empty_db, "head")
    for key, values in _all_values(dsn).items():
        assert values >= before[key] | ADDED[key], key


def test_ac1_downgrade_refuses_while_used(empty_db: Config) -> None:
    dsn = _owner(empty_db)
    command.upgrade(empty_db, "head")
    ids = _workspace(dsn, TENANT_C)
    a2a_thread = _thread(dsn, TENANT_C, "a2a")
    uses: list[tuple[str, str, Any]] = [
        (
            "approvals",
            "DELETE FROM approvals WHERE id = :id",
            _approval(dsn, TENANT_C, channel="a2a"),
        ),
        (
            "approvals",
            "DELETE FROM approvals WHERE id = :id",
            _approval(dsn, TENANT_C, automation="external_agents"),
        ),
        (
            "approvals",
            "DELETE FROM approvals WHERE id = :id",
            _approval(dsn, TENANT_C, action="submit_booking_request", channel=None),
        ),
        (
            "approvals",
            "DELETE FROM approvals WHERE id = :id",
            _approval(dsn, TENANT_C, action="verify_agent_endpoint", channel=None),
        ),
        ("messages", "DELETE FROM messages WHERE thread_id = :id", ids["thread"]),
        ("message_threads", "DELETE FROM message_threads WHERE id = :id", a2a_thread),
    ]
    _message(dsn, TENANT_C, ids["thread"], "a2a")
    # Each use alone blocks the downgrade, naming its table; the database is left at head.
    for index, (_, delete, row) in enumerate(uses):
        later = {t for t, _, _ in uses[index:]}
        with pytest.raises(RuntimeError) as refused:
            command.downgrade(empty_db, PARENT)
        named = re.search(r"in (\w+) use", str(refused.value))
        assert named is not None
        assert named.group(1) in later
        assert _tables(dsn) == set(TENANT_TABLES)
        assert "a2a" in _values(dsn, "messages", "channel")
        run(dsn, delete, TENANT_C, id=row)
    # Nothing uses an added value any more: the downgrade runs, then back to head.
    command.downgrade(empty_db, PARENT)
    assert _tables(dsn) == set()
    command.upgrade(empty_db, "head")


# ---------------------------------------------------------------- AC2 never automatic


def test_ac2_db_refuses_automatic(empty_db: Config) -> None:
    dsn = _owner(empty_db)
    command.upgrade(empty_db, "head")
    _workspace(dsn, TENANT_D)
    for action in ACTIONS:
        for level in ("ask_if_unsure", "act_then_tell"):
            with pytest.raises(DBAPIError, match="ck_autonomy_policies_never_automatic"):
                _policy(
                    dsn,
                    TENANT_D,
                    automation="logistics_desk",
                    action=action,
                    level=level,
                    cls="regular_forwarder",
                )
        # `always_ask` is the only level either action may have.
        _policy(dsn, TENANT_D, automation="purser", action=action, cls="regular_forwarder")
    # An approval decided by a policy can't be either action.
    policy = _policy(dsn, TENANT_D, automation="purser", action="send_message", level="always_ask")
    for action in ACTIONS:
        with pytest.raises(DBAPIError, match="ck_approvals_auto_only_when_allowed"):
            _approval(dsn, TENANT_D, automation="purser", action=action, policy=policy)
        # A person's approval of the same action is fine.
        _approval(dsn, TENANT_D, automation="purser", action=action, channel=None)
    # The external_agents automation itself may act under a policy (its message actions).
    _policy(
        dsn,
        TENANT_D,
        automation="external_agents",
        action="send_buyer_update",
        level="act_then_tell",
        cls="customer",
    )


def test_ac2_external_client_draft_asks() -> None:
    """A draft from the customer's own AI client (#152, automation `purser`) carries
    `external_client_draft`: a person approves it, whatever the policy allows."""
    view = ActionView(
        AutomationKey.PURSER,
        ActionType.SEND_MESSAGE,
        "email",
        uuid.uuid4(),
        None,
        None,
        Provenance.DETERMINISTIC,
        ContentProvenance.TEMPLATE,
    )
    policy = PolicyView(
        AutomationKey.PURSER,
        ActionType.SEND_MESSAGE,
        RecipientClass.REGULAR_FORWARDER,
        AutonomyLevel.ACT_THEN_TELL,
    )
    recipient = RecipientView(RecipientClass.REGULAR_FORWARDER)
    for flags in (
        [RiskFlag.EXTERNAL_CLIENT_DRAFT.value],
        [RiskFlag.AGENT_CHANNEL.value],
        [RiskFlag.EXTERNAL_CLIENT_DRAFT.value, RiskFlag.AGENT_CHANNEL.value],
    ):
        d = decide_route(view, policy, Decimal("1"), flags, recipient)
        assert d.route is ApprovalRoute.REQUIRE_APPROVAL
        assert d.reason is RouteReason.RISK_FLAGS


# ---------------------------------------------------------------- AC6 tenant isolation


def test_ac6_tenant_isolation(empty_db: Config) -> None:
    owner = _owner(empty_db)
    command.upgrade(empty_db, "head")
    a = _workspace(owner, TENANT_A)
    b = _workspace(owner, TENANT_B)
    _rows(owner, TENANT_A, a)
    params_b = _rows(owner, TENANT_B, b)
    app = _app(owner)
    for table in TENANT_TABLES:
        assert _count(app, f"SELECT count(*) FROM {table}", TENANT_B) == 1, table
        assert (
            _count(app, f"SELECT count(*) FROM {table} WHERE tenant_id = '{TENANT_A}'", TENANT_B)
            == 0
        ), table
    # Writing a row with tenant A's id as tenant B is refused as well.
    endpoint_a = uuid.uuid4()
    params = _params(TENANT_A, a, endpoint_a)
    for table in TENANT_TABLES:
        with pytest.raises(DBAPIError, match="row-level security"):
            run(app, INSERTS[table], TENANT_B, **params)
    # Tenant B can't update or delete tenant A's rows either (they are invisible to it).
    for table in TENANT_TABLES:
        run(app, f"DELETE FROM {table} WHERE tenant_id = '{TENANT_A}'", TENANT_B)
        assert (
            _count(app, f"SELECT count(*) FROM {table} WHERE tenant_id = '{TENANT_A}'", TENANT_A)
            >= 1
        ), table
    assert params_b["endpoint"] != endpoint_a


# ---------------------------------------------------------------- AC7 table constraints


def test_ac7_constraints(empty_db: Config) -> None:
    dsn = _owner(empty_db)
    command.upgrade(empty_db, "head")
    ids = _workspace(dsn, TENANT_E)
    params = _rows(dsn, TENANT_E, ids)
    grant = (
        "INSERT INTO mcp_client_grants (id, tenant_id, membership_id, client_id, client_name,"
        " scopes) VALUES (gen_random_uuid(), :t, :membership, 'other-client', 'x', "
    )
    connection = (
        "INSERT INTO partner_connections (id, tenant_id, party_id, kind, name, base_url, tools)"
        " VALUES (gen_random_uuid(), :t, :party, "
    )
    endpoint = (
        "INSERT INTO party_agent_endpoints (id, tenant_id, party_id, url, skills, status,"
        " verified_at, agent_card, card_hash, disclosure_profile) VALUES (gen_random_uuid(), :t,"
        " :party, "
    )
    good_url = "'https://card.buyer.example/a2a'"
    task = (
        "INSERT INTO a2a_tasks (id, tenant_id, endpoint_id, remote_task_id, direction, state,"
        " payload_hash) VALUES (gen_random_uuid(), :t, :endpoint, 'r-2', "
    )
    log = (
        "INSERT INTO external_call_logs (id, tenant_id, connector_type, connector_id, tool,"
        " status, latency_ms) VALUES (gen_random_uuid(), :t, "
    )
    for bad in (
        # http URLs
        f"{connection}'mcp', 'n', 'http://mcp.forwarder.example/mcp', CAST('[]' AS jsonb))",
        f"{endpoint}'http://card.buyer.example/a2a', ARRAY[]::varchar[], 'pending', NULL, NULL,"
        " NULL, CAST('{}' AS jsonb))",
        # a scope outside the three; empty scopes
        f"{grant}ARRAY['mcp:write']::varchar[])",
        f"{grant}ARRAY[]::varchar[])",
        # a skill outside the three
        f"{endpoint}{good_url}, ARRAY['wire_money']::varchar[], 'pending', NULL, NULL, NULL,"
        " CAST('{}' AS jsonb))",
        # verified without verified_at
        f"{endpoint}{good_url}, ARRAY[]::varchar[], 'verified', NULL, NULL, NULL,"
        " CAST('{}' AS jsonb))",
        # card_hash without agent_card, and the other way round
        f"{endpoint}{good_url}, ARRAY[]::varchar[], 'pending', NULL, NULL, '{HASH}',"
        " CAST('{}' AS jsonb))",
        f"{endpoint}{good_url}, ARRAY[]::varchar[], 'pending', NULL, CAST('{{}}' AS jsonb), NULL,"
        " CAST('{}' AS jsonb))",
        # a card hash that isn't lowercase hex64; a disclosure profile that isn't an object
        f"{endpoint}{good_url}, ARRAY[]::varchar[], 'pending', NULL, CAST('{{}}' AS jsonb),"
        f" '{HASH.upper()}', CAST('{{}}' AS jsonb))",
        f"{endpoint}{good_url}, ARRAY[]::varchar[], 'pending', NULL, NULL, NULL,"
        " CAST('[]' AS jsonb))",
        f"{endpoint}{good_url}, ARRAY[]::varchar[], 'trusted', NULL, NULL, NULL,"
        " CAST('{}' AS jsonb))",
        # partner connection kind, status, tools shape
        f"{connection}'rest', 'n', 'https://x.forwarder.example/', CAST('[]' AS jsonb))",
        f"{connection}'mcp', 'n', 'https://x.forwarder.example/', CAST('{{}}' AS jsonb))",
        # task direction, state, payload hash
        f"{task}'sideways', 'submitted', '{HASH}')",
        f"{task}'outbound', 'done', '{HASH}')",
        f"{task}'outbound', 'working', 'not-a-hash')",
        # a negative latency; unknown connector type and status
        f"{log}'a2a', :endpoint, 'x', 'ok', -1)",
        f"{log}'webhook', :endpoint, 'x', 'ok', 1)",
        f"{log}'a2a', :endpoint, 'x', 'maybe', 1)",
    ):
        with pytest.raises(DBAPIError, match="check"):
            run(dsn, bad, TENANT_E, **params)

    # A second live grant for the same member and client is refused; once revoked, it's free.
    again = INSERTS["mcp_client_grants"]
    with pytest.raises(DBAPIError, match="uq_mcp_client_grants_live_client"):
        run(dsn, again, TENANT_E, **params)
    run(dsn, "UPDATE mcp_client_grants SET revoked_at = now()", TENANT_E)
    run(dsn, again, TENANT_E, **params)

    # One live connection per URL; one non-rejected endpoint per URL.
    with pytest.raises(DBAPIError, match="uq_partner_connections_live_url"):
        run(dsn, INSERTS["partner_connections"], TENANT_E, **params)
    second = {**params, "endpoint": uuid.uuid4()}
    with pytest.raises(DBAPIError, match="uq_party_agent_endpoints_live_url"):
        run(dsn, INSERTS["party_agent_endpoints"], TENANT_E, **second)
    run(dsn, "UPDATE party_agent_endpoints SET status = 'rejected'", TENANT_E)
    run(dsn, INSERTS["party_agent_endpoints"], TENANT_E, **second)
    # The same remote task twice in one direction is refused.
    with pytest.raises(DBAPIError, match="uq_a2a_tasks_tenant_id"):
        run(dsn, INSERTS["a2a_tasks"], TENANT_E, **params)

    # The edge cases that must pass: verified with a time and a card; no latency.
    run(
        dsn,
        f"{endpoint}'https://verified.buyer.example/a2a', ARRAY['request_quotation',"
        f" 'document_request']::varchar[], 'verified', now(), CAST('{{}}' AS jsonb), '{HASH}',"
        ' CAST(\'{"share": ["shipment_status"]}\' AS jsonb))',
        TENANT_E,
        **params,
    )
    run(dsn, f"{log}'partner', :endpoint, 'track', 'denied', NULL)", TENANT_E, **params)
    # An endpoint with tasks can't be removed (RESTRICT); a removed thread leaves the task.
    with pytest.raises(DBAPIError, match="foreign key"):
        run(dsn, "DELETE FROM party_agent_endpoints WHERE id = :endpoint", TENANT_E, **params)
    run(dsn, "DELETE FROM message_threads WHERE id = :thread", TENANT_E, **params)
    [(thread,)] = run(
        dsn, "SELECT thread_id FROM a2a_tasks WHERE endpoint_id = :endpoint", TENANT_E, **params
    )
    assert thread is None
