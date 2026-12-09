"""AG4 wave base: external systems tables, external_agents switch, booking and endpoint actions

Revision ID: 0612
Revises: 0603
Create Date: 2026-12-09

Written by hand (#138, ADR 0268).

- AI switch and automation key `external_agents` (`ai_feature_settings.feature`,
  `approvals.automation`, `autonomy_policies.automation`).
- Never-automatic actions `submit_booking_request` and `verify_agent_endpoint`: the action-type
  CHECKs widen, and both join the never-automatic lists of `ck_approvals_auto_only_when_allowed`
  and `ck_autonomy_policies_never_automatic` (their live definitions rewritten, as in 0498).
- Thread channel `a2a` (`message_threads.channel`, `messages.channel`, and `approvals.channel`,
  which keeps its `channel IS NULL OR …` form). `messages` is partitioned: the CHECK on the parent
  reaches every partition.
- Tenant tables (forced RLS): `mcp_client_grants`, `partner_connections`,
  `party_agent_endpoints`, `a2a_tasks`, `external_call_logs`.

Every CHECK other modules extend too is widened from what the database allows *now*. The
downgrade refuses while an approval, message thread or message uses a value added here (approvals
are kept by RESTRICT keys from `outbound_messages` and sent history must survive); otherwise it
drops the tables, deletes the settings rows (`ai_feature_settings`, `autonomy_policies`) that use
the added values, and removes exactly those values.
"""

from __future__ import annotations

import re
from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects import postgresql

from app.db.rls import tenant_rls_sql

revision: str = "0612"
down_revision: str | None = "0603"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None

FEATURE = "external_agents"
ACTIONS = ("submit_booking_request", "verify_agent_endpoint")
CHANNEL = "a2a"
# Values this migration adds to CHECK constraints other modules extend too.
ADDED: dict[tuple[str, str], tuple[str, ...]] = {
    ("ai_feature_settings", "feature"): (FEATURE,),
    ("approvals", "automation"): (FEATURE,),
    ("autonomy_policies", "automation"): (FEATURE,),
    ("approvals", "action_type"): ACTIONS,
    ("autonomy_policies", "action_type"): ACTIONS,
    ("message_threads", "channel"): (CHANNEL,),
    ("messages", "channel"): (CHANNEL,),
    ("approvals", "channel"): (CHANNEL,),
}
# CHECKs whose column may be NULL: rebuilt as `col IS NULL OR col IN (…)`.
NULLABLE: frozenset[tuple[str, str]] = frozenset({("approvals", "channel")})
# CHECKs that carry the never-automatic list (migrations 0012, 0026, 0498), rebuilt in their exact
# form around the list the database holds now.
SENSITIVE = "'government', 'new_recipient'"
NEVER_CHECKS: dict[tuple[str, str], str] = {
    ("approvals", "ck_approvals_auto_only_when_allowed"): (
        "autonomy_policy_id IS NULL OR (action_type NOT IN ({never}) AND "
        f"(recipient_class IS NULL OR recipient_class NOT IN ({SENSITIVE})) AND NOT first_contact)"
    ),
    ("autonomy_policies", "ck_autonomy_policies_never_automatic"): (
        "level = 'always_ask' OR (action_type NOT IN ({never}) "
        f"AND recipient_class NOT IN ({SENSITIVE}))"
    ),
}
# Rows that make the downgrade refuse: history it must not delete.
IN_USE: dict[str, str] = {
    "approvals": (
        f"automation = '{FEATURE}' OR action_type IN ('{ACTIONS[0]}', '{ACTIONS[1]}') "
        f"OR channel = '{CHANNEL}'"
    ),
    "message_threads": f"channel = '{CHANNEL}'",
    "messages": f"channel = '{CHANNEL}'",
}
TENANT_TABLES = (
    "mcp_client_grants",
    "partner_connections",
    "party_agent_endpoints",
    "a2a_tasks",
    "external_call_logs",
)
SCOPES = ("mcp:read", "mcp:draft", "mcp:read_external_content")
CONNECTION_KINDS = ("mcp",)
CONNECTION_STATUSES = ("pending", "active", "paused", "error", "disconnected")
ENDPOINT_STATUSES = ("pending", "verified", "rejected", "suspended")
SKILLS = ("request_quotation", "shipment_status", "document_request")
DIRECTIONS = ("inbound", "outbound")
TASK_STATES = (
    "submitted",
    "working",
    "input_required",
    "auth_required",
    "completed",
    "canceled",
    "failed",
    "rejected",
)
CONNECTOR_TYPES = ("mcp_grant", "partner", "a2a")
CALL_STATUSES = ("ok", "denied", "error", "rate_limited", "blocked")
HEX64 = r"^[0-9a-f]{64}$"


def _in(values: Sequence[str]) -> str:
    return ", ".join(f"'{v}'" for v in values)


def _name(table: str, column: str) -> str:
    return f"ck_{table}_{column}_valid"


def _definition(table: str, name: str) -> str:
    return str(
        op.get_bind()
        .execute(
            sa.text(
                "SELECT pg_get_constraintdef(oid) FROM pg_constraint "
                "WHERE conname = :name AND conrelid = CAST(:table AS regclass)"
            ),
            {"name": name, "table": table},
        )
        .scalar_one()
    )


def _live_values(table: str, column: str) -> tuple[str, ...]:
    """The values the column's CHECK allows today (whatever migrations ran before)."""
    return tuple(dict.fromkeys(re.findall(r"'([^']+)'", _definition(table, _name(table, column)))))


def _set(table: str, column: str, values: Sequence[str]) -> None:
    expression = f"{column} IN ({_in(values)})"
    if (table, column) in NULLABLE:
        expression = f"{column} IS NULL OR {expression}"
    op.execute(f"ALTER TABLE {table} DROP CONSTRAINT IF EXISTS {_name(table, column)}")
    op.execute(f"ALTER TABLE {table} ADD CONSTRAINT {_name(table, column)} CHECK ({expression})")


def _replace(table: str, name: str, expression: str) -> None:
    op.execute(f"ALTER TABLE {table} DROP CONSTRAINT {name}")
    op.execute(f"ALTER TABLE {table} ADD CONSTRAINT {name} CHECK ({expression})")


def _never_list(table: str, name: str) -> tuple[str, ...]:
    """The action types the CHECK keeps from running on their own today: the quoted values
    between `action_type` and `recipient_class` in its live definition."""
    definition = _definition(table, name)
    part = definition.split("action_type", 1)[1].split("recipient_class", 1)[0]
    return tuple(dict.fromkeys(re.findall(r"'([^']+)'", part)))


def _unforced(table: str, statement: str) -> None:
    """A statement over every workspace's rows: FORCE RLS hides them even from the owner, so it
    is lifted for this one statement, inside the migration's transaction."""
    op.execute(f"ALTER TABLE {table} NO FORCE ROW LEVEL SECURITY")
    op.execute(statement)
    op.execute(f"ALTER TABLE {table} FORCE ROW LEVEL SECURITY")


def _count(table: str, where: str) -> int:
    op.execute(f"ALTER TABLE {table} NO FORCE ROW LEVEL SECURITY")
    found = int(
        op.get_bind().execute(sa.text(f"SELECT count(*) FROM {table} WHERE {where}")).scalar_one()
    )
    op.execute(f"ALTER TABLE {table} FORCE ROW LEVEL SECURITY")
    return found


def _timestamps(*, updated: bool = True) -> list[sa.Column[object]]:
    columns = [
        sa.Column(
            "created_at",
            sa.DateTime(timezone=True),
            server_default=sa.text("now()"),
            nullable=False,
        )
    ]
    if updated:
        columns.append(
            sa.Column(
                "updated_at",
                sa.DateTime(timezone=True),
                server_default=sa.text("now()"),
                nullable=False,
            )
        )
    return columns


def _tenant_columns() -> list[sa.Column[object]]:
    return [
        sa.Column("id", sa.Uuid(), nullable=False),
        sa.Column("tenant_id", sa.Uuid(), nullable=False),
        *_timestamps(),
    ]


def _audit_columns() -> list[sa.Column[object]]:
    return [
        sa.Column("created_by", sa.Uuid(), nullable=True),
        sa.Column("updated_by", sa.Uuid(), nullable=True),
    ]


def _version() -> sa.Column[object]:
    return sa.Column("version", sa.Integer(), server_default="1", nullable=False)


def _fk(table: str, column: str, ref: str, ondelete: str) -> sa.ForeignKeyConstraint:
    return sa.ForeignKeyConstraint(
        [column], [f"{ref}.id"], name=op.f(f"fk_{table}_{column}_{ref}"), ondelete=ondelete
    )


def _check(table: str, name: str, sql: str) -> sa.CheckConstraint:
    return sa.CheckConstraint(sql, name=op.f(f"ck_{table}_{name}"))


def _status(default: str) -> sa.Column[object]:
    return sa.Column(
        "status", sa.String(length=16), server_default=sa.text(f"'{default}'"), nullable=False
    )


def upgrade() -> None:
    for (table, column), values in ADDED.items():
        current = _live_values(table, column)
        _set(table, column, (*current, *(v for v in values if v not in current)))

    for (table, name), expression in NEVER_CHECKS.items():
        never = _never_list(table, name)
        missing = tuple(a for a in ACTIONS if a not in never)
        if missing:
            _replace(table, name, expression.format(never=_in((*never, *missing))))

    t = "mcp_client_grants"
    op.create_table(
        t,
        *_tenant_columns(),
        *_audit_columns(),
        _version(),
        sa.Column("membership_id", sa.Uuid(), nullable=False),
        sa.Column("client_id", sa.String(length=255), nullable=False),
        sa.Column("client_name", sa.String(length=200), nullable=False),
        sa.Column("scopes", postgresql.ARRAY(sa.String(length=32)), nullable=False),
        sa.Column("last_used_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("revoked_at", sa.DateTime(timezone=True), nullable=True),
        _check(t, "scopes_valid", f"scopes <@ ARRAY[{_in(SCOPES)}]::varchar[]"),
        _check(t, "scopes_not_empty", "cardinality(scopes) >= 1"),
        _fk(t, "membership_id", "memberships", "CASCADE"),
        sa.PrimaryKeyConstraint("id", name=op.f(f"pk_{t}")),
    )
    op.create_index(op.f(f"ix_{t}_tenant_id"), t, ["tenant_id"])
    op.create_index("ix_mcp_client_grants_member", t, ["tenant_id", "membership_id"])
    op.create_index(
        "uq_mcp_client_grants_live_client",
        t,
        ["tenant_id", "membership_id", "client_id"],
        unique=True,
        postgresql_where=sa.text("revoked_at IS NULL"),
    )

    t = "partner_connections"
    op.create_table(
        t,
        *_tenant_columns(),
        *_audit_columns(),
        sa.Column("archived_at", sa.DateTime(timezone=True), nullable=True),
        _version(),
        sa.Column("party_id", sa.Uuid(), nullable=False),
        sa.Column("kind", sa.String(length=16), nullable=False),
        sa.Column("name", sa.String(length=120), nullable=False),
        sa.Column("base_url", sa.Text(), nullable=False),
        sa.Column("auth_ref", sa.String(length=200), nullable=True),
        sa.Column(
            "tools",
            postgresql.JSONB(astext_type=sa.Text()),
            server_default=sa.text("'[]'::jsonb"),
            nullable=False,
        ),
        _status("pending"),
        sa.Column("last_checked_at", sa.DateTime(timezone=True), nullable=True),
        _check(t, "kind_valid", f"kind IN ({_in(CONNECTION_KINDS)})"),
        _check(t, "status_valid", f"status IN ({_in(CONNECTION_STATUSES)})"),
        _check(t, "base_url_https", "base_url LIKE 'https://%'"),
        _check(t, "tools_array", "jsonb_typeof(tools) = 'array'"),
        _fk(t, "party_id", "parties", "RESTRICT"),
        sa.PrimaryKeyConstraint("id", name=op.f(f"pk_{t}")),
    )
    op.create_index(op.f(f"ix_{t}_tenant_id"), t, ["tenant_id"])
    op.create_index(
        "uq_partner_connections_live_url",
        t,
        ["tenant_id", "base_url"],
        unique=True,
        postgresql_where=sa.text("archived_at IS NULL"),
    )

    t = "party_agent_endpoints"
    op.create_table(
        t,
        *_tenant_columns(),
        *_audit_columns(),
        _version(),
        sa.Column("party_id", sa.Uuid(), nullable=False),
        sa.Column("url", sa.Text(), nullable=False),
        sa.Column("agent_card", postgresql.JSONB(astext_type=sa.Text()), nullable=True),
        sa.Column("card_hash", sa.String(length=64), nullable=True),
        sa.Column(
            "skills",
            postgresql.ARRAY(sa.String(length=32)),
            server_default=sa.text("'{}'"),
            nullable=False,
        ),
        sa.Column(
            "disclosure_profile",
            postgresql.JSONB(astext_type=sa.Text()),
            server_default=sa.text("'{}'::jsonb"),
            nullable=False,
        ),
        _status("pending"),
        sa.Column("verified_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("verified_by", sa.Uuid(), nullable=True),
        _check(t, "status_valid", f"status IN ({_in(ENDPOINT_STATUSES)})"),
        _check(t, "skills_valid", f"skills <@ ARRAY[{_in(SKILLS)}]::varchar[]"),
        _check(t, "url_https", "url LIKE 'https://%'"),
        _check(t, "card_pair", "(agent_card IS NULL) = (card_hash IS NULL)"),
        _check(t, "card_hash_hex", f"card_hash ~ '{HEX64}'"),
        _check(t, "disclosure_profile_object", "jsonb_typeof(disclosure_profile) = 'object'"),
        _check(t, "verified_has_time", "status <> 'verified' OR verified_at IS NOT NULL"),
        _fk(t, "party_id", "parties", "RESTRICT"),
        _fk(t, "verified_by", "users", "SET NULL"),
        sa.PrimaryKeyConstraint("id", name=op.f(f"pk_{t}")),
    )
    op.create_index(op.f(f"ix_{t}_tenant_id"), t, ["tenant_id"])
    op.create_index("ix_party_agent_endpoints_party", t, ["tenant_id", "party_id"])
    op.create_index(
        "uq_party_agent_endpoints_live_url",
        t,
        ["tenant_id", "url"],
        unique=True,
        postgresql_where=sa.text("status <> 'rejected'"),
    )

    t = "a2a_tasks"
    op.create_table(
        t,
        *_tenant_columns(),
        _version(),
        sa.Column("endpoint_id", sa.Uuid(), nullable=False),
        sa.Column("remote_task_id", sa.String(length=200), nullable=False),
        sa.Column("direction", sa.String(length=8), nullable=False),
        sa.Column("state", sa.String(length=16), nullable=False),
        sa.Column("thread_id", sa.Uuid(), nullable=True),
        sa.Column("payload_hash", sa.String(length=64), nullable=False),
        _check(t, "direction_valid", f"direction IN ({_in(DIRECTIONS)})"),
        _check(t, "state_valid", f"state IN ({_in(TASK_STATES)})"),
        _check(t, "payload_hash_hex", f"payload_hash ~ '{HEX64}'"),
        _fk(t, "endpoint_id", "party_agent_endpoints", "RESTRICT"),
        _fk(t, "thread_id", "message_threads", "SET NULL"),
        sa.UniqueConstraint(
            "tenant_id",
            "endpoint_id",
            "direction",
            "remote_task_id",
            name=op.f(f"uq_{t}_tenant_id"),
        ),
        sa.PrimaryKeyConstraint("id", name=op.f(f"pk_{t}")),
    )
    op.create_index(op.f(f"ix_{t}_tenant_id"), t, ["tenant_id"])

    t = "external_call_logs"
    op.create_table(
        t,
        sa.Column("id", sa.Uuid(), nullable=False),
        sa.Column("tenant_id", sa.Uuid(), nullable=False),
        sa.Column(
            "at", sa.DateTime(timezone=True), server_default=sa.text("now()"), nullable=False
        ),
        sa.Column("connector_type", sa.String(length=16), nullable=False),
        sa.Column("connector_id", sa.Uuid(), nullable=False),
        sa.Column("tool", sa.String(length=120), nullable=False),
        sa.Column("status", sa.String(length=16), nullable=False),
        sa.Column("latency_ms", sa.Integer(), nullable=True),
        sa.Column("error_code", sa.String(length=64), nullable=True),
        _check(t, "connector_type_valid", f"connector_type IN ({_in(CONNECTOR_TYPES)})"),
        _check(t, "status_valid", f"status IN ({_in(CALL_STATUSES)})"),
        _check(t, "latency_non_negative", "latency_ms IS NULL OR latency_ms >= 0"),
        sa.PrimaryKeyConstraint("id", name=op.f(f"pk_{t}")),
    )
    op.create_index(op.f(f"ix_{t}_tenant_id"), t, ["tenant_id"])
    op.create_index("ix_external_call_logs_at", t, ["tenant_id", sa.text("at DESC")])
    op.create_index(
        "ix_external_call_logs_connector",
        t,
        ["tenant_id", "connector_type", "connector_id", sa.text("at DESC")],
    )

    for table in TENANT_TABLES:
        for statement in tenant_rls_sql(table):
            op.execute(statement)


def downgrade() -> None:
    for table, where in IN_USE.items():
        found = _count(table, where)
        if found:
            raise RuntimeError(
                f"Migration 0612 can't be downgraded: {found} row(s) in {table} use a value it "
                "added (external_agents, submit_booking_request, verify_agent_endpoint or a2a). "
                "They are history other records point at; remove them deliberately first."
            )

    # Dropping a table drops its indexes, constraints, grants and policy with it. Tasks go before
    # endpoints (`a2a_tasks.endpoint_id` is a RESTRICT key).
    for table in reversed(TENANT_TABLES):
        op.drop_table(table)

    # Settings rows only the values added here allow go first (no approval points at them: the
    # refusal above found none using these values); then exactly those values leave the
    # constraints, and values other modules added stay.
    _unforced("ai_feature_settings", f"DELETE FROM ai_feature_settings WHERE feature = '{FEATURE}'")
    _unforced(
        "autonomy_policies",
        f"DELETE FROM autonomy_policies WHERE automation = '{FEATURE}'"
        f" OR action_type IN ({_in(ACTIONS)})",
    )
    for (table, name), expression in NEVER_CHECKS.items():
        never = _never_list(table, name)
        if any(a in never for a in ACTIONS):
            _replace(
                table,
                name,
                expression.format(never=_in(tuple(v for v in never if v not in ACTIONS))),
            )
    for (table, column), values in ADDED.items():
        _set(table, column, tuple(v for v in _live_values(table, column) if v not in values))
