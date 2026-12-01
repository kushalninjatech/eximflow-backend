"""tally sync: bridge keys and machines, mapping, masters, party ledgers, jobs, sync items

Revision ID: 0060
Revises: 0057
Create Date: 2026-12-02

ADR 0115-0118. Seven tenant tables under forced RLS. Bridge requests find their workspace through
`tenant_for_tally_bridge_key(text)`, a SECURITY DEFINER function owned by the scheduler role that
returns a tenant id only, for a key that is active and not past its rotation overlap (the ADR 0009
§6 / ADR 0035 §4 pattern). The key's hash is checked afterwards, inside the tenant's transaction.
"""

from __future__ import annotations

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects import postgresql

from app.db.rls import APP_ROLE, SCHEDULER_ROLE, tenant_rls_sql

revision: str = "0060"
down_revision: str | None = "0057"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None

TABLES = (
    "tally_bridges",
    "tally_masters",
    "tally_settings",
    "tally_bridge_keys",
    "tally_jobs",
    "tally_party_ledgers",
    "tally_sync_items",
)

KEY_LOOKUP = """
CREATE FUNCTION tenant_for_tally_bridge_key(p_key_id text)
RETURNS uuid LANGUAGE sql STABLE SECURITY DEFINER
SET search_path = public, pg_temp AS $$
    SELECT tenant_id FROM tally_bridge_keys
    WHERE key_id = p_key_id AND status = 'active'
      AND (expires_at IS NULL OR expires_at > now())
    LIMIT 1
$$
"""


def upgrade() -> None:
    op.create_table(
        "tally_bridges",
        sa.Column("machine_name", sa.String(length=100), nullable=False),
        sa.Column("bridge_version", sa.String(length=32), nullable=False),
        sa.Column("tally_version", sa.String(length=64), nullable=True),
        sa.Column("companies", postgresql.ARRAY(sa.String(length=200)), nullable=False),
        sa.Column("registered_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("last_seen_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("last_ip", sa.String(length=64), nullable=True),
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
        sa.PrimaryKeyConstraint("id", name=op.f("pk_tally_bridges")),
    )
    op.create_index(
        op.f("ix_tally_bridges_tenant_id"), "tally_bridges", ["tenant_id"], unique=False
    )
    op.create_index(
        "uq_tally_bridges_machine", "tally_bridges", ["tenant_id", "machine_name"], unique=True
    )
    op.create_table(
        "tally_masters",
        sa.Column("kind", sa.String(length=16), nullable=False),
        sa.Column("name", sa.String(length=200), nullable=False),
        sa.Column("parent", sa.String(length=200), nullable=True),
        sa.Column("synced_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("id", sa.Uuid(), nullable=False),
        sa.Column("tenant_id", sa.Uuid(), nullable=False),
        sa.CheckConstraint(
            "kind IN ('ledger', 'group', 'voucher_type', 'stock_item')",
            name=op.f("ck_tally_masters_kind_valid"),
        ),
        sa.PrimaryKeyConstraint("id", name=op.f("pk_tally_masters")),
    )
    op.create_index(
        op.f("ix_tally_masters_tenant_id"), "tally_masters", ["tenant_id"], unique=False
    )
    op.create_index(
        "uq_tally_masters_name", "tally_masters", ["tenant_id", "kind", "name"], unique=True
    )
    op.create_table(
        "tally_settings",
        sa.Column("enabled", sa.Boolean(), nullable=False),
        sa.Column("company_name", sa.String(length=200), nullable=True),
        sa.Column("sync_from", sa.Date(), nullable=True),
        sa.Column("sales_ledger", sa.String(length=200), nullable=True),
        sa.Column("credit_note_ledger", sa.String(length=200), nullable=True),
        sa.Column("debit_note_ledger", sa.String(length=200), nullable=True),
        sa.Column("bank_ledger", sa.String(length=200), nullable=True),
        sa.Column("bank_ledgers", postgresql.JSONB(astext_type=sa.Text()), nullable=False),
        sa.Column("bank_charges_ledger", sa.String(length=200), nullable=True),
        sa.Column("forex_gain_loss_ledger", sa.String(length=200), nullable=True),
        sa.Column("round_off_ledger", sa.String(length=200), nullable=True),
        sa.Column("tax_ledger", sa.String(length=200), nullable=True),
        sa.Column("sales_voucher_type", sa.String(length=200), nullable=False),
        sa.Column("receipt_voucher_type", sa.String(length=200), nullable=False),
        sa.Column("credit_note_voucher_type", sa.String(length=200), nullable=False),
        sa.Column("debit_note_voucher_type", sa.String(length=200), nullable=False),
        sa.Column("party_ledger_template", sa.String(length=200), nullable=False),
        sa.Column("customer_group", sa.String(length=200), nullable=False),
        sa.Column("party_ledgers", postgresql.JSONB(astext_type=sa.Text()), nullable=False),
        sa.Column("currency_mode", sa.String(length=16), nullable=False),
        sa.Column("rate_source", sa.String(length=16), nullable=False),
        sa.Column("rate_max_age_days", sa.Integer(), nullable=False),
        sa.Column("masters_synced_at", sa.DateTime(timezone=True), nullable=True),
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
            "currency_mode IN ('base')", name=op.f("ck_tally_settings_currency_mode_valid")
        ),
        sa.CheckConstraint(
            "rate_source IN ('any', 'reference', 'bank', 'manual')",
            name=op.f("ck_tally_settings_rate_source_valid"),
        ),
        sa.CheckConstraint(
            "NOT enabled OR company_name IS NOT NULL",
            name=op.f("ck_tally_settings_company_when_enabled"),
        ),
        sa.CheckConstraint(
            "rate_max_age_days BETWEEN 0 AND 366", name=op.f("ck_tally_settings_rate_age_range")
        ),
        sa.PrimaryKeyConstraint("id", name=op.f("pk_tally_settings")),
    )
    op.create_index(
        op.f("ix_tally_settings_tenant_id"), "tally_settings", ["tenant_id"], unique=False
    )
    op.create_index("uq_tally_settings_tenant", "tally_settings", ["tenant_id"], unique=True)
    op.create_table(
        "tally_bridge_keys",
        sa.Column("key_id", sa.String(length=16), nullable=False),
        sa.Column("secret_hash", sa.String(length=64), nullable=False),
        sa.Column("label", sa.String(length=100), nullable=False),
        sa.Column("status", sa.String(length=16), nullable=False),
        sa.Column("expires_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("replaced_by_id", sa.Uuid(), nullable=True),
        sa.Column("revoked_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("revoked_by", sa.Uuid(), nullable=True),
        sa.Column("last_used_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("last_used_ip", sa.String(length=64), nullable=True),
        sa.Column("bridge_id", sa.Uuid(), nullable=True),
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
        sa.CheckConstraint(
            "(status = 'revoked') = (revoked_at IS NOT NULL)",
            name=op.f("ck_tally_bridge_keys_revoked_when_revoked"),
        ),
        sa.CheckConstraint(
            "key_id ~ '^[a-z2-7]{16}$'", name=op.f("ck_tally_bridge_keys_key_id_format")
        ),
        sa.CheckConstraint(
            "secret_hash ~ '^[0-9a-f]{64}$'", name=op.f("ck_tally_bridge_keys_secret_hash_format")
        ),
        sa.CheckConstraint(
            "status IN ('active', 'revoked')", name=op.f("ck_tally_bridge_keys_status_valid")
        ),
        sa.ForeignKeyConstraint(
            ["bridge_id"],
            ["tally_bridges.id"],
            name=op.f("fk_tally_bridge_keys_bridge_id_tally_bridges"),
            ondelete="SET NULL",
        ),
        sa.ForeignKeyConstraint(
            ["replaced_by_id"],
            ["tally_bridge_keys.id"],
            name=op.f("fk_tally_bridge_keys_replaced_by_id_tally_bridge_keys"),
            ondelete="SET NULL",
        ),
        sa.PrimaryKeyConstraint("id", name=op.f("pk_tally_bridge_keys")),
    )
    op.create_index(
        "ix_tally_bridge_keys_status", "tally_bridge_keys", ["tenant_id", "status"], unique=False
    )
    op.create_index(
        op.f("ix_tally_bridge_keys_tenant_id"), "tally_bridge_keys", ["tenant_id"], unique=False
    )
    op.create_index("uq_tally_bridge_keys_key_id", "tally_bridge_keys", ["key_id"], unique=True)
    op.create_table(
        "tally_jobs",
        sa.Column("bridge_id", sa.Uuid(), nullable=False),
        sa.Column("key_id", sa.Uuid(), nullable=True),
        sa.Column("status", sa.String(length=16), nullable=False),
        sa.Column("company_name", sa.String(length=200), nullable=False),
        sa.Column("leased_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("lease_expires_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("completed_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("item_count", sa.Integer(), nullable=False),
        sa.Column("result_digest", sa.String(length=64), nullable=True),
        sa.Column("result_summary", postgresql.JSONB(astext_type=sa.Text()), nullable=True),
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
            "status IN ('leased', 'completed', 'expired')", name=op.f("ck_tally_jobs_status_valid")
        ),
        sa.ForeignKeyConstraint(
            ["bridge_id"],
            ["tally_bridges.id"],
            name=op.f("fk_tally_jobs_bridge_id_tally_bridges"),
            ondelete="RESTRICT",
        ),
        sa.ForeignKeyConstraint(
            ["key_id"],
            ["tally_bridge_keys.id"],
            name=op.f("fk_tally_jobs_key_id_tally_bridge_keys"),
            ondelete="SET NULL",
        ),
        sa.PrimaryKeyConstraint("id", name=op.f("pk_tally_jobs")),
    )
    op.create_index(op.f("ix_tally_jobs_bridge_id"), "tally_jobs", ["bridge_id"], unique=False)
    op.create_index(
        "ix_tally_jobs_open",
        "tally_jobs",
        ["tenant_id", "status", "lease_expires_at"],
        unique=False,
    )
    op.create_index(op.f("ix_tally_jobs_tenant_id"), "tally_jobs", ["tenant_id"], unique=False)
    op.create_table(
        "tally_party_ledgers",
        sa.Column("party_id", sa.Uuid(), nullable=False),
        sa.Column("ledger_name", sa.String(length=200), nullable=False),
        sa.Column("created_by_sync", sa.Boolean(), nullable=False),
        sa.Column("synced_version", sa.Integer(), nullable=False),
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
        sa.ForeignKeyConstraint(
            ["party_id"],
            ["parties.id"],
            name=op.f("fk_tally_party_ledgers_party_id_parties"),
            ondelete="RESTRICT",
        ),
        sa.PrimaryKeyConstraint("id", name=op.f("pk_tally_party_ledgers")),
    )
    op.create_index(
        op.f("ix_tally_party_ledgers_tenant_id"), "tally_party_ledgers", ["tenant_id"], unique=False
    )
    op.create_index(
        "uq_tally_party_ledgers_party",
        "tally_party_ledgers",
        ["tenant_id", "party_id"],
        unique=True,
    )
    op.create_table(
        "tally_sync_items",
        sa.Column("kind", sa.String(length=32), nullable=False),
        sa.Column("source_type", sa.String(length=32), nullable=False),
        sa.Column("source_id", sa.Uuid(), nullable=False),
        sa.Column("source_ref", sa.String(length=200), nullable=True),
        sa.Column("party_id", sa.Uuid(), nullable=True),
        sa.Column("revision", sa.Integer(), nullable=False),
        sa.Column("idempotency_key", sa.String(length=200), nullable=False),
        sa.Column("status", sa.String(length=24), nullable=False),
        sa.Column("attempts", sa.Integer(), nullable=False),
        sa.Column("generation", sa.Integer(), nullable=False),
        sa.Column("next_attempt_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("job_id", sa.Uuid(), nullable=True),
        sa.Column("depends_on_id", sa.Uuid(), nullable=True),
        sa.Column("payload", postgresql.JSONB(astext_type=sa.Text()), nullable=True),
        sa.Column("error_code", sa.String(length=48), nullable=True),
        sa.Column("error_message", sa.String(length=500), nullable=True),
        sa.Column("error_detail", postgresql.JSONB(astext_type=sa.Text()), nullable=True),
        sa.Column("tally_id", sa.String(length=64), nullable=True),
        sa.Column("voucher_type", sa.String(length=200), nullable=True),
        sa.Column("voucher_number", sa.String(length=64), nullable=True),
        sa.Column("voucher_date", sa.Date(), nullable=True),
        sa.Column("last_attempt_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("succeeded_at", sa.DateTime(timezone=True), nullable=True),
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
        sa.CheckConstraint(
            "kind IN ('ledger', 'sales_voucher', 'receipt_voucher', 'credit_note_voucher', 'debit_note_voucher', 'cancel_voucher', 'export_masters')",
            name=op.f("ck_tally_sync_items_kind_valid"),
        ),
        sa.CheckConstraint(
            "source_type IN ('party', 'invoice', 'invoice_note', 'payment_allocation', 'workspace')",
            name=op.f("ck_tally_sync_items_source_type_valid"),
        ),
        sa.CheckConstraint(
            "status <> 'leased' OR job_id IS NOT NULL",
            name=op.f("ck_tally_sync_items_leased_has_job"),
        ),
        sa.CheckConstraint(
            "status IN ('pending', 'leased', 'succeeded', 'failed', 'needs_attention', 'cancelled', 'superseded')",
            name=op.f("ck_tally_sync_items_status_valid"),
        ),
        sa.CheckConstraint(
            "attempts >= 0 AND generation >= 0",
            name=op.f("ck_tally_sync_items_counters_non_negative"),
        ),
        sa.ForeignKeyConstraint(
            ["depends_on_id"],
            ["tally_sync_items.id"],
            name=op.f("fk_tally_sync_items_depends_on_id_tally_sync_items"),
            ondelete="SET NULL",
        ),
        sa.ForeignKeyConstraint(
            ["job_id"],
            ["tally_jobs.id"],
            name=op.f("fk_tally_sync_items_job_id_tally_jobs"),
            ondelete="SET NULL",
        ),
        sa.PrimaryKeyConstraint("id", name=op.f("pk_tally_sync_items")),
    )
    op.create_index(
        "ix_tally_sync_items_due",
        "tally_sync_items",
        ["tenant_id", "status", "next_attempt_at"],
        unique=False,
    )
    op.create_index("ix_tally_sync_items_job", "tally_sync_items", ["job_id"], unique=False)
    op.create_index(
        "ix_tally_sync_items_log",
        "tally_sync_items",
        ["tenant_id", "created_at", "id"],
        unique=False,
    )
    op.create_index(
        op.f("ix_tally_sync_items_party_id"), "tally_sync_items", ["party_id"], unique=False
    )
    op.create_index(
        "ix_tally_sync_items_source",
        "tally_sync_items",
        ["tenant_id", "source_type", "source_id"],
        unique=False,
    )
    op.create_index(
        op.f("ix_tally_sync_items_tenant_id"), "tally_sync_items", ["tenant_id"], unique=False
    )
    op.create_index(
        "uq_tally_sync_items_key", "tally_sync_items", ["tenant_id", "idempotency_key"], unique=True
    )

    for table in TABLES:
        for statement in tenant_rls_sql(table):
            op.execute(statement)

    op.execute(KEY_LOOKUP)
    op.execute(f"GRANT SELECT ON tally_bridge_keys TO {SCHEDULER_ROLE}")
    # The scheduler role owns the function (it bypasses RLS) and may create nothing else.
    op.execute(f"GRANT CREATE ON SCHEMA public TO {SCHEDULER_ROLE}")
    op.execute(f"ALTER FUNCTION tenant_for_tally_bridge_key(text) OWNER TO {SCHEDULER_ROLE}")
    op.execute(f"REVOKE CREATE ON SCHEMA public FROM {SCHEDULER_ROLE}")
    op.execute("REVOKE ALL ON FUNCTION tenant_for_tally_bridge_key(text) FROM PUBLIC")
    op.execute(f"GRANT EXECUTE ON FUNCTION tenant_for_tally_bridge_key(text) TO {APP_ROLE}")


def downgrade() -> None:
    op.execute("DROP FUNCTION IF EXISTS tenant_for_tally_bridge_key(text)")
    op.execute(f"REVOKE ALL ON tally_bridge_keys FROM {SCHEDULER_ROLE}")
    op.drop_index("uq_tally_sync_items_key", table_name="tally_sync_items")
    op.drop_index(op.f("ix_tally_sync_items_tenant_id"), table_name="tally_sync_items")
    op.drop_index("ix_tally_sync_items_source", table_name="tally_sync_items")
    op.drop_index(op.f("ix_tally_sync_items_party_id"), table_name="tally_sync_items")
    op.drop_index("ix_tally_sync_items_log", table_name="tally_sync_items")
    op.drop_index("ix_tally_sync_items_job", table_name="tally_sync_items")
    op.drop_index("ix_tally_sync_items_due", table_name="tally_sync_items")
    op.drop_table("tally_sync_items")
    op.drop_index("uq_tally_party_ledgers_party", table_name="tally_party_ledgers")
    op.drop_index(op.f("ix_tally_party_ledgers_tenant_id"), table_name="tally_party_ledgers")
    op.drop_table("tally_party_ledgers")
    op.drop_index(op.f("ix_tally_jobs_tenant_id"), table_name="tally_jobs")
    op.drop_index("ix_tally_jobs_open", table_name="tally_jobs")
    op.drop_index(op.f("ix_tally_jobs_bridge_id"), table_name="tally_jobs")
    op.drop_table("tally_jobs")
    op.drop_index("uq_tally_bridge_keys_key_id", table_name="tally_bridge_keys")
    op.drop_index(op.f("ix_tally_bridge_keys_tenant_id"), table_name="tally_bridge_keys")
    op.drop_index("ix_tally_bridge_keys_status", table_name="tally_bridge_keys")
    op.drop_table("tally_bridge_keys")
    op.drop_index("uq_tally_settings_tenant", table_name="tally_settings")
    op.drop_index(op.f("ix_tally_settings_tenant_id"), table_name="tally_settings")
    op.drop_table("tally_settings")
    op.drop_index("uq_tally_masters_name", table_name="tally_masters")
    op.drop_index(op.f("ix_tally_masters_tenant_id"), table_name="tally_masters")
    op.drop_table("tally_masters")
    op.drop_index("uq_tally_bridges_machine", table_name="tally_bridges")
    op.drop_index(op.f("ix_tally_bridges_tenant_id"), table_name="tally_bridges")
    op.drop_table("tally_bridges")
