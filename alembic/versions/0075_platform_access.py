"""platform access: custom roles and field-level hiding, workspace API keys, outbound webhooks

Revision ID: 0075
Revises: 0073
Create Date: 2026-12-02

ADR 0145-0147. Six tenant tables under forced RLS plus `memberships.custom_role_id`:

- `custom_roles`: a named set of permissions and hidden fields;
- `api_keys`: workspace API keys acting for a member, limited to scopes (SHA-256 of the token
  only); `api_key_requests`: the audit of key use;
- `webhook_subscriptions` (signing secrets encrypted by the app, ADR 0067),
  `webhook_deliveries` (each carried by an outbox item, hard rule 4) and
  `webhook_delivery_attempts`.

A request with a key finds its workspace through `tenant_for_api_key(text)`, a SECURITY DEFINER
function owned by the scheduler role that returns a tenant id only (the ADR 0009 §6 pattern);
the token's hash is compared afterwards inside the tenant's transaction. Two purge functions
drop key-use rows and delivery logs past their retention (maintenance job).

Notification kinds gain `integration_failed` (a webhook subscription turned off after repeated
failures). Like every migration that changes a shared CHECK list, it extends the live constraint
and its downgrade removes only its own value.
"""

from __future__ import annotations

import re
from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects import postgresql

from app.db.rls import APP_ROLE, SCHEDULER_ROLE, tenant_rls_sql

revision: str = "0075"
down_revision: str | None = "0073"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None

TABLES = (
    "custom_roles",
    "webhook_subscriptions",
    "api_keys",
    "webhook_deliveries",
    "api_key_requests",
    "webhook_delivery_attempts",
)

KEY_LOOKUP = """
CREATE FUNCTION tenant_for_api_key(p_key_id text)
RETURNS uuid LANGUAGE sql STABLE SECURITY DEFINER
SET search_path = public, pg_temp AS $$
    SELECT tenant_id FROM api_keys
    WHERE key_id = p_key_id AND status = 'active'
      AND (expires_at IS NULL OR expires_at > now())
    LIMIT 1
$$
"""

PURGE_KEY_REQUESTS = """
CREATE FUNCTION purge_api_key_requests(p_before timestamptz, p_max integer)
RETURNS integer LANGUAGE plpgsql SECURITY DEFINER
SET search_path = public, pg_temp AS $fn$
DECLARE
  n integer;
BEGIN
  DELETE FROM api_key_requests WHERE id IN (
    SELECT id FROM api_key_requests WHERE created_at < p_before LIMIT greatest(p_max, 0)
  );
  GET DIAGNOSTICS n = ROW_COUNT;
  RETURN n;
END
$fn$
"""

# Deliveries whose outbox item is finished (or gone); attempts go with them (ON DELETE CASCADE).
PURGE_DELIVERIES = """
CREATE FUNCTION purge_webhook_deliveries(p_before timestamptz, p_max integer)
RETURNS integer LANGUAGE plpgsql SECURITY DEFINER
SET search_path = public, pg_temp AS $fn$
DECLARE
  n integer;
BEGIN
  DELETE FROM webhook_deliveries WHERE id IN (
    SELECT d.id FROM webhook_deliveries d
    LEFT JOIN outbox o ON o.id = d.outbox_item_id
    WHERE d.created_at < p_before
      AND (o.id IS NULL OR o.status IN ('sent', 'failed', 'cancelled'))
    LIMIT greatest(p_max, 0)
  );
  GET DIAGNOSTICS n = ROW_COUNT;
  RETURN n;
END
$fn$
"""

# Values this migration adds to CHECK constraints other modules extend too.
ADDED: dict[tuple[str, str], tuple[str, ...]] = {
    ("notifications", "kind"): ("integration_failed",),
}


def _name(table: str, column: str) -> str:
    return f"ck_{table}_{column}_valid"


def _live_values(table: str, column: str) -> tuple[str, ...]:
    """The values the column's CHECK allows today (whatever migrations ran before)."""
    definition = (
        op.get_bind()
        .execute(
            sa.text(
                "SELECT pg_get_constraintdef(oid) FROM pg_constraint "
                "WHERE conname = :name AND conrelid = CAST(:table AS regclass)"
            ),
            {"name": _name(table, column), "table": table},
        )
        .scalar_one()
    )
    return tuple(dict.fromkeys(re.findall(r"'([^']+)'", str(definition))))


def _set(table: str, column: str, values: Sequence[str]) -> None:
    allowed = ", ".join(f"'{v}'" for v in values)
    op.execute(f"ALTER TABLE {table} DROP CONSTRAINT IF EXISTS {_name(table, column)}")
    op.execute(
        f"ALTER TABLE {table} ADD CONSTRAINT {_name(table, column)} CHECK ({column} IN ({allowed}))"
    )


FUNCTIONS = (
    ("tenant_for_api_key", "text"),
    ("purge_api_key_requests", "timestamptz, integer"),
    ("purge_webhook_deliveries", "timestamptz, integer"),
)


def upgrade() -> None:
    op.create_table(
        "custom_roles",
        sa.Column("name", sa.String(length=80), nullable=False),
        sa.Column("description", sa.String(length=500), nullable=True),
        sa.Column("permissions", postgresql.ARRAY(sa.String(length=40)), nullable=False),
        sa.Column("hidden_fields", postgresql.JSONB(astext_type=sa.Text()), nullable=False),
        sa.Column("id", sa.Uuid(), nullable=False),
        sa.Column("tenant_id", sa.Uuid(), nullable=False),
        sa.Column(
            "created_at",
            sa.DateTime(timezone=True),
            server_default=sa.text("now()"),
            nullable=False,
        ),
        sa.Column(
            "updated_at",
            sa.DateTime(timezone=True),
            server_default=sa.text("now()"),
            nullable=False,
        ),
        sa.Column("created_by", sa.Uuid(), nullable=True),
        sa.Column("updated_by", sa.Uuid(), nullable=True),
        sa.Column("archived_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("version", sa.Integer(), nullable=False),
        sa.CheckConstraint("length(trim(name)) > 0", name=op.f("ck_custom_roles_name_not_blank")),
        sa.PrimaryKeyConstraint("id", name=op.f("pk_custom_roles")),
    )
    op.create_index(op.f("ix_custom_roles_tenant_id"), "custom_roles", ["tenant_id"], unique=False)
    op.create_index(
        "uq_custom_roles_name",
        "custom_roles",
        ["tenant_id", sa.literal_column("lower(name)")],
        unique=True,
        postgresql_where=sa.text("archived_at IS NULL"),
    )
    op.create_table(
        "webhook_subscriptions",
        sa.Column("url", sa.String(length=2000), nullable=False),
        sa.Column("description", sa.String(length=300), nullable=True),
        sa.Column("event_types", postgresql.ARRAY(sa.String(length=60)), nullable=False),
        sa.Column("role", sa.String(length=16), nullable=True),
        sa.Column("custom_role_id", sa.Uuid(), nullable=True),
        sa.Column("secret", sa.Text(), nullable=False),
        sa.Column("previous_secret", sa.Text(), nullable=True),
        sa.Column("previous_secret_expires_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("status", sa.String(length=16), nullable=False),
        sa.Column("disabled_reason", sa.String(length=16), nullable=True),
        sa.Column("disabled_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("consecutive_failures", sa.Integer(), nullable=False),
        sa.Column("failing_since", sa.DateTime(timezone=True), nullable=True),
        sa.Column("last_success_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("last_failure_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("id", sa.Uuid(), nullable=False),
        sa.Column("tenant_id", sa.Uuid(), nullable=False),
        sa.Column(
            "created_at",
            sa.DateTime(timezone=True),
            server_default=sa.text("now()"),
            nullable=False,
        ),
        sa.Column(
            "updated_at",
            sa.DateTime(timezone=True),
            server_default=sa.text("now()"),
            nullable=False,
        ),
        sa.Column("created_by", sa.Uuid(), nullable=True),
        sa.Column("updated_by", sa.Uuid(), nullable=True),
        sa.Column("archived_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("version", sa.Integer(), nullable=False),
        sa.CheckConstraint(
            "disabled_reason IS NULL OR disabled_reason IN ('manual', 'failing')",
            name=op.f("ck_webhook_subscriptions_disabled_reason_valid"),
        ),
        sa.CheckConstraint(
            "role IS NULL OR role <> 'owner'", name=op.f("ck_webhook_subscriptions_role_not_owner")
        ),
        sa.CheckConstraint(
            "status IN ('active', 'disabled')", name=op.f("ck_webhook_subscriptions_status_valid")
        ),
        sa.CheckConstraint(
            "(role IS NULL) <> (custom_role_id IS NULL)",
            name=op.f("ck_webhook_subscriptions_one_role"),
        ),
        sa.CheckConstraint(
            "consecutive_failures >= 0", name=op.f("ck_webhook_subscriptions_failures_not_negative")
        ),
        sa.ForeignKeyConstraint(
            ["custom_role_id"],
            ["custom_roles.id"],
            name=op.f("fk_webhook_subscriptions_custom_role_id_custom_roles"),
            ondelete="RESTRICT",
        ),
        sa.PrimaryKeyConstraint("id", name=op.f("pk_webhook_subscriptions")),
    )
    op.create_index(
        "ix_webhook_subscriptions_live",
        "webhook_subscriptions",
        ["tenant_id", "status"],
        unique=False,
    )
    op.create_index(
        op.f("ix_webhook_subscriptions_tenant_id"),
        "webhook_subscriptions",
        ["tenant_id"],
        unique=False,
    )
    op.create_table(
        "api_keys",
        sa.Column("name", sa.String(length=100), nullable=False),
        sa.Column("key_id", sa.String(length=16), nullable=False),
        sa.Column("secret_hash", sa.String(length=64), nullable=False),
        sa.Column("member_id", sa.Uuid(), nullable=False),
        sa.Column("scopes", postgresql.ARRAY(sa.String(length=40)), nullable=False),
        sa.Column("status", sa.String(length=16), nullable=False),
        sa.Column("expires_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("rotated_from_id", sa.Uuid(), nullable=True),
        sa.Column("rotated_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("revoked_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("revoked_by", sa.Uuid(), nullable=True),
        sa.Column("last_used_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("last_used_ip", sa.String(length=64), nullable=True),
        sa.Column("ip_allowlist", postgresql.ARRAY(sa.String(length=64)), nullable=False),
        sa.Column("rate_limit_per_minute", sa.Integer(), nullable=True),
        sa.Column("id", sa.Uuid(), nullable=False),
        sa.Column("tenant_id", sa.Uuid(), nullable=False),
        sa.Column(
            "created_at",
            sa.DateTime(timezone=True),
            server_default=sa.text("now()"),
            nullable=False,
        ),
        sa.Column(
            "updated_at",
            sa.DateTime(timezone=True),
            server_default=sa.text("now()"),
            nullable=False,
        ),
        sa.Column("created_by", sa.Uuid(), nullable=True),
        sa.Column("updated_by", sa.Uuid(), nullable=True),
        sa.Column("version", sa.Integer(), nullable=False),
        sa.CheckConstraint(
            "(status = 'revoked') = (revoked_at IS NOT NULL)",
            name=op.f("ck_api_keys_revoked_has_time"),
        ),
        sa.CheckConstraint(
            "scopes <@ ARRAY['shipments:read', 'shipments:write', 'orders:read', 'orders:write', 'parties:read', 'parties:write', 'products:read', 'products:write', 'documents:read', 'invoices:read', 'payments:read', 'reference:read']::varchar[]",
            name=op.f("ck_api_keys_scopes_valid"),
        ),
        sa.CheckConstraint(
            "status IN ('active', 'revoked')", name=op.f("ck_api_keys_status_valid")
        ),
        sa.CheckConstraint("cardinality(scopes) > 0", name=op.f("ck_api_keys_scopes_not_empty")),
        sa.CheckConstraint(
            "rate_limit_per_minute IS NULL OR rate_limit_per_minute > 0",
            name=op.f("ck_api_keys_rate_limit_positive"),
        ),
        sa.ForeignKeyConstraint(
            ["member_id"],
            ["memberships.id"],
            name=op.f("fk_api_keys_member_id_memberships"),
            ondelete="RESTRICT",
        ),
        sa.ForeignKeyConstraint(
            ["rotated_from_id"],
            ["api_keys.id"],
            name=op.f("fk_api_keys_rotated_from_id_api_keys"),
            ondelete="SET NULL",
        ),
        sa.PrimaryKeyConstraint("id", name=op.f("pk_api_keys")),
    )
    op.create_index("ix_api_keys_member", "api_keys", ["tenant_id", "member_id"], unique=False)
    op.create_index(op.f("ix_api_keys_tenant_id"), "api_keys", ["tenant_id"], unique=False)
    op.create_index("uq_api_keys_key_id", "api_keys", ["key_id"], unique=True)
    op.create_table(
        "webhook_deliveries",
        sa.Column("subscription_id", sa.Uuid(), nullable=False),
        sa.Column("event_id", sa.Uuid(), nullable=False),
        sa.Column("event_type", sa.String(length=60), nullable=False),
        sa.Column("source", sa.String(length=16), nullable=False),
        sa.Column("payload", postgresql.JSONB(astext_type=sa.Text()), nullable=False),
        sa.Column("outbox_item_id", sa.Uuid(), nullable=True),
        sa.Column("redelivery_of_id", sa.Uuid(), nullable=True),
        sa.Column("requested_by", sa.Uuid(), nullable=True),
        sa.Column("attempts", sa.Integer(), nullable=False),
        sa.Column("last_attempt_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("last_status_code", sa.Integer(), nullable=True),
        sa.Column("last_error", sa.String(length=300), nullable=True),
        sa.Column("delivered_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("id", sa.Uuid(), nullable=False),
        sa.Column("tenant_id", sa.Uuid(), nullable=False),
        sa.Column(
            "created_at",
            sa.DateTime(timezone=True),
            server_default=sa.text("now()"),
            nullable=False,
        ),
        sa.Column(
            "updated_at",
            sa.DateTime(timezone=True),
            server_default=sa.text("now()"),
            nullable=False,
        ),
        sa.CheckConstraint(
            "source IN ('event', 'test', 'redelivery')",
            name=op.f("ck_webhook_deliveries_source_valid"),
        ),
        sa.ForeignKeyConstraint(
            ["outbox_item_id"],
            ["outbox.id"],
            name=op.f("fk_webhook_deliveries_outbox_item_id_outbox"),
            ondelete="SET NULL",
        ),
        sa.ForeignKeyConstraint(
            ["redelivery_of_id"],
            ["webhook_deliveries.id"],
            name=op.f("fk_webhook_deliveries_redelivery_of_id_webhook_deliveries"),
            ondelete="SET NULL",
        ),
        sa.ForeignKeyConstraint(
            ["subscription_id"],
            ["webhook_subscriptions.id"],
            name=op.f("fk_webhook_deliveries_subscription_id_webhook_subscriptions"),
            ondelete="CASCADE",
        ),
        sa.PrimaryKeyConstraint("id", name=op.f("pk_webhook_deliveries")),
    )
    op.create_index(
        "ix_webhook_deliveries_created", "webhook_deliveries", ["created_at"], unique=False
    )
    op.create_index(
        "ix_webhook_deliveries_subscription",
        "webhook_deliveries",
        ["tenant_id", "subscription_id", "created_at"],
        unique=False,
    )
    op.create_index(
        op.f("ix_webhook_deliveries_tenant_id"), "webhook_deliveries", ["tenant_id"], unique=False
    )
    op.create_index(
        "uq_webhook_deliveries_event",
        "webhook_deliveries",
        ["tenant_id", "subscription_id", "event_id"],
        unique=True,
        postgresql_where=sa.text("source = 'event'"),
    )
    op.create_table(
        "api_key_requests",
        sa.Column("api_key_id", sa.Uuid(), nullable=False),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("method", sa.String(length=8), nullable=False),
        sa.Column("operation", sa.String(length=80), nullable=True),
        sa.Column("path", sa.String(length=500), nullable=False),
        sa.Column("ip", sa.String(length=64), nullable=True),
        sa.Column("request_id", sa.String(length=64), nullable=True),
        sa.Column("outcome", sa.String(length=24), nullable=False),
        sa.Column("id", sa.Uuid(), nullable=False),
        sa.Column("tenant_id", sa.Uuid(), nullable=False),
        sa.CheckConstraint(
            "outcome IN ('allowed', 'route_not_public', 'scope_missing', 'ip_denied', 'rate_limited')",
            name=op.f("ck_api_key_requests_outcome_valid"),
        ),
        sa.ForeignKeyConstraint(
            ["api_key_id"],
            ["api_keys.id"],
            name=op.f("fk_api_key_requests_api_key_id_api_keys"),
            ondelete="CASCADE",
        ),
        sa.PrimaryKeyConstraint("id", name=op.f("pk_api_key_requests")),
    )
    op.create_index("ix_api_key_requests_created", "api_key_requests", ["created_at"], unique=False)
    op.create_index(
        "ix_api_key_requests_key",
        "api_key_requests",
        ["tenant_id", "api_key_id", "created_at"],
        unique=False,
    )
    op.create_index(
        op.f("ix_api_key_requests_tenant_id"), "api_key_requests", ["tenant_id"], unique=False
    )
    op.create_table(
        "webhook_delivery_attempts",
        sa.Column("delivery_id", sa.Uuid(), nullable=False),
        sa.Column("attempt_no", sa.Integer(), nullable=False),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("succeeded", sa.Boolean(), nullable=False),
        sa.Column("status_code", sa.Integer(), nullable=True),
        sa.Column("duration_ms", sa.Integer(), nullable=True),
        sa.Column("error", sa.String(length=300), nullable=True),
        sa.Column("response_excerpt", sa.String(length=500), nullable=True),
        sa.Column("id", sa.Uuid(), nullable=False),
        sa.Column("tenant_id", sa.Uuid(), nullable=False),
        sa.ForeignKeyConstraint(
            ["delivery_id"],
            ["webhook_deliveries.id"],
            name=op.f("fk_webhook_delivery_attempts_delivery_id_webhook_deliveries"),
            ondelete="CASCADE",
        ),
        sa.PrimaryKeyConstraint("id", name=op.f("pk_webhook_delivery_attempts")),
    )
    op.create_index(
        "ix_webhook_delivery_attempts_delivery",
        "webhook_delivery_attempts",
        ["tenant_id", "delivery_id", "attempt_no"],
        unique=False,
    )
    op.create_index(
        op.f("ix_webhook_delivery_attempts_tenant_id"),
        "webhook_delivery_attempts",
        ["tenant_id"],
        unique=False,
    )
    op.add_column("memberships", sa.Column("custom_role_id", sa.Uuid(), nullable=True))
    op.create_index(
        op.f("ix_memberships_custom_role_id"), "memberships", ["custom_role_id"], unique=False
    )
    op.create_foreign_key(
        op.f("fk_memberships_custom_role_id_custom_roles"),
        "memberships",
        "custom_roles",
        ["custom_role_id"],
        ["id"],
        ondelete="RESTRICT",
    )

    for table in TABLES:
        for statement in tenant_rls_sql(table):
            op.execute(statement)

    for (table, column), values in ADDED.items():
        current = _live_values(table, column)
        _set(table, column, (*current, *(v for v in values if v not in current)))

    op.execute(KEY_LOOKUP)
    op.execute(PURGE_KEY_REQUESTS)
    op.execute(PURGE_DELIVERIES)
    op.execute(f"GRANT SELECT ON api_keys TO {SCHEDULER_ROLE}")
    op.execute(f"GRANT SELECT, DELETE ON api_key_requests, webhook_deliveries TO {SCHEDULER_ROLE}")
    op.execute(f"GRANT SELECT ON webhook_delivery_attempts, outbox TO {SCHEDULER_ROLE}")
    op.execute(f"GRANT DELETE ON webhook_delivery_attempts TO {SCHEDULER_ROLE}")
    # The scheduler role owns the functions (it bypasses RLS) and may create nothing else.
    op.execute(f"GRANT CREATE ON SCHEMA public TO {SCHEDULER_ROLE}")
    for name, args in FUNCTIONS:
        op.execute(f"ALTER FUNCTION {name}({args}) OWNER TO {SCHEDULER_ROLE}")
    op.execute(f"REVOKE CREATE ON SCHEMA public FROM {SCHEDULER_ROLE}")
    for name, args in FUNCTIONS:
        op.execute(f"REVOKE ALL ON FUNCTION {name}({args}) FROM PUBLIC")
        op.execute(f"GRANT EXECUTE ON FUNCTION {name}({args}) TO {APP_ROLE}")


def downgrade() -> None:
    # Rows only the values added here allow go first; then exactly those values leave the
    # constraints (values other modules added stay).
    op.execute("ALTER TABLE notifications NO FORCE ROW LEVEL SECURITY")
    op.execute("DELETE FROM notifications WHERE kind = 'integration_failed'")
    op.execute("ALTER TABLE notifications FORCE ROW LEVEL SECURITY")
    for (table, column), values in ADDED.items():
        _set(table, column, tuple(v for v in _live_values(table, column) if v not in values))
    for name, args in FUNCTIONS:
        op.execute(f"DROP FUNCTION IF EXISTS {name}({args})")
    op.execute(f"REVOKE ALL ON api_keys, api_key_requests FROM {SCHEDULER_ROLE}")
    op.execute(f"REVOKE ALL ON webhook_deliveries, webhook_delivery_attempts FROM {SCHEDULER_ROLE}")
    op.drop_constraint(
        op.f("fk_memberships_custom_role_id_custom_roles"), "memberships", type_="foreignkey"
    )
    op.drop_index(op.f("ix_memberships_custom_role_id"), table_name="memberships")
    op.drop_column("memberships", "custom_role_id")
    for table in reversed(TABLES):
        op.drop_table(table)
