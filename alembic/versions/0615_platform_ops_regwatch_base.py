"""Platform operators and the regulatory-watch base: global tables and the platform workspace

Revision ID: 0615
Revises: 0613
Create Date: 2026-12-09

Written by hand (#168, ADR 0269, ADR 0210 §10).

- `tenants.is_platform` (default false), `ck_tenants_platform_has_no_org` and the partial unique
  index `uq_tenants_platform`; then the platform system workspace row is upserted with its fixed id
  (a re-upgrade after a downgrade revives the tombstoned row).
- Seven global tables (no `tenant_id`, no RLS): `platform_operators`, `ops_audit`, `reg_sources`,
  `reg_snapshots`, `pack_change_proposals`, `pack_updates`, `published_ai_metrics`. The app role
  gets SELECT, INSERT, UPDATE on the four maintained ones and only SELECT, INSERT on the three
  append-only ones (`ops_audit`, `reg_snapshots`, `pack_updates`); no DELETE on any.

The downgrade drops the tables children first, tombstones the platform row (`status = 'deleted'`,
so tenant-table rows that carry its id keep a valid tenant), then drops the guards and the column.
"""

from __future__ import annotations

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects import postgresql

from app.db.rls import APP_ROLE, global_table_sql

revision: str = "0615"
down_revision: str | None = "0613"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None

# Inlined, as migrations never import app constants that may change
# (`app.core.platform_ops_constants.PLATFORM_TENANT_ID`).
PLATFORM_TENANT_ID = "00000000-0000-4000-a000-000000000001"

OPERATOR_ROLES = ("operator", "reviewer")
SOURCE_KINDS = ("html", "pdf", "rss", "api")
SOURCE_STATUSES = ("ok", "failing", "blocked_by_terms")
PROPOSAL_KINDS = ("parameter", "threshold", "incentive", "declaration", "tax_id", "document")
VALUE_TYPES = ("decimal", "percent", "days", "months", "money", "text", "list", "date")
PROPOSAL_STATUSES = ("proposed", "approved", "applied", "rejected", "superseded")

MAINTAINED = ("platform_operators", "reg_sources", "pack_change_proposals", "published_ai_metrics")
APPEND_ONLY = ("ops_audit", "reg_snapshots", "pack_updates")
# Children before parents (RESTRICT and self references).
DROP_ORDER = (
    "pack_change_proposals",
    "reg_snapshots",
    "reg_sources",
    "pack_updates",
    "published_ai_metrics",
    "ops_audit",
    "platform_operators",
)


def _in(values: Sequence[str]) -> str:
    return ", ".join(f"'{v}'" for v in values)


def _id() -> sa.Column[object]:
    return sa.Column("id", sa.Uuid(), nullable=False)


def _ts(name: str, *, default_now: bool = True, nullable: bool = False) -> sa.Column[object]:
    return sa.Column(
        name,
        sa.DateTime(timezone=True),
        server_default=sa.text("now()") if default_now else None,
        nullable=nullable,
    )


def _fk(table: str, column: str, ref: str, ondelete: str | None = None) -> sa.ForeignKeyConstraint:
    return sa.ForeignKeyConstraint(
        [column], [f"{ref}.id"], name=op.f(f"fk_{table}_{column}_{ref}"), ondelete=ondelete
    )


def _check(table: str, name: str, sql: str) -> sa.CheckConstraint:
    return sa.CheckConstraint(sql, name=op.f(f"ck_{table}_{name}"))


def _pk(table: str) -> sa.PrimaryKeyConstraint:
    return sa.PrimaryKeyConstraint("id", name=op.f(f"pk_{table}"))


def _jsonb(name: str, default: str | None) -> sa.Column[object]:
    return sa.Column(
        name,
        postgresql.JSONB(astext_type=sa.Text()),
        server_default=sa.text(f"'{default}'::jsonb") if default is not None else None,
        nullable=default is None,
    )


def upgrade() -> None:
    # ---------------------------------------------------------------- the platform workspace
    op.add_column(
        "tenants",
        sa.Column("is_platform", sa.Boolean(), server_default=sa.false(), nullable=False),
    )
    op.create_check_constraint(
        op.f("ck_tenants_platform_has_no_org"),
        "tenants",
        "NOT is_platform OR external_org_id IS NULL",
    )
    op.create_index(
        "uq_tenants_platform",
        "tenants",
        ["is_platform"],
        unique=True,
        postgresql_where=sa.text("is_platform"),
    )
    op.execute(
        "INSERT INTO tenants (id, name, slug, status, home_cell, country, base_currency, "
        "timezone, locale, fiscal_year_start_month, trade_roles, signatories, external_org_id, "
        "is_platform) VALUES "
        f"('{PLATFORM_TENANT_ID}', 'EximFlow platform', 'eximflow-platform', 'active', "
        "'platform', 'IN', 'USD', 'UTC', 'en', 1, ARRAY['exporter'], '[]'::jsonb, NULL, true) "
        "ON CONFLICT (id) DO UPDATE SET is_platform = true, status = 'active'"
    )

    # ---------------------------------------------------------------- operators and audit
    t = "platform_operators"
    op.create_table(
        t,
        _id(),
        _ts("created_at"),
        sa.Column("user_id", sa.Uuid(), nullable=False),
        sa.Column("role", sa.String(length=16), nullable=False),
        sa.Column("added_by", sa.Uuid(), nullable=True),
        _ts("added_at"),
        sa.Column("revoked_by", sa.Uuid(), nullable=True),
        _ts("revoked_at", default_now=False, nullable=True),
        sa.Column("note", sa.String(length=500), nullable=True),
        _check(t, "role_valid", f"role IN ({_in(OPERATOR_ROLES)})"),
        _fk(t, "user_id", "users", "RESTRICT"),
        _fk(t, "added_by", "users"),
        _fk(t, "revoked_by", "users"),
        _pk(t),
    )
    op.create_index(
        "uq_platform_operators_active",
        t,
        ["user_id"],
        unique=True,
        postgresql_where=sa.text("revoked_at IS NULL"),
    )

    t = "ops_audit"
    op.create_table(
        t,
        _id(),
        _ts("created_at"),
        _ts("at"),
        sa.Column("actor_user_id", sa.Uuid(), nullable=True),
        sa.Column("actor_label", sa.String(length=120), nullable=False),
        sa.Column("action", sa.String(length=80), nullable=False),
        sa.Column("target_type", sa.String(length=40), nullable=False),
        sa.Column("target_id", sa.String(length=64), nullable=False),
        _jsonb("details", "{}"),
        sa.Column("request_id", sa.String(length=64), nullable=True),
        _fk(t, "actor_user_id", "users"),
        _pk(t),
    )
    op.create_index("ix_ops_audit_at", t, [sa.text("at DESC")])
    op.create_index("ix_ops_audit_target", t, ["target_type", "target_id"])

    # ---------------------------------------------------------------- regulatory sources
    t = "reg_sources"
    op.create_table(
        t,
        _id(),
        _ts("created_at"),
        _ts("updated_at"),
        sa.Column("version", sa.Integer(), server_default="1", nullable=False),
        sa.Column("pack", sa.String(length=8), nullable=False),
        sa.Column("regulator", sa.String(length=200), nullable=False),
        sa.Column("url", sa.String(length=2048), nullable=False),
        sa.Column("kind", sa.String(length=8), nullable=False),
        sa.Column("fetch_interval_hours", sa.Integer(), server_default="24", nullable=False),
        sa.Column("status", sa.String(length=20), server_default=sa.text("'ok'"), nullable=False),
        sa.Column("robots_ok", sa.Boolean(), nullable=True),
        _ts("terms_checked_at", default_now=False, nullable=True),
        _ts("last_checked_at", default_now=False, nullable=True),
        _ts("last_change_at", default_now=False, nullable=True),
        sa.Column("active", sa.Boolean(), server_default=sa.true(), nullable=False),
        sa.Column("created_by", sa.Uuid(), nullable=True),
        _check(t, "kind_valid", f"kind IN ({_in(SOURCE_KINDS)})"),
        _check(t, "status_valid", f"status IN ({_in(SOURCE_STATUSES)})"),
        _check(t, "fetch_interval_hours_range", "fetch_interval_hours BETWEEN 1 AND 720"),
        _fk(t, "created_by", "users"),
        sa.UniqueConstraint("pack", "url", name="uq_reg_sources_pack_url"),
        _pk(t),
    )

    t = "reg_snapshots"
    op.create_table(
        t,
        _id(),
        _ts("created_at"),
        sa.Column("source_id", sa.Uuid(), nullable=False),
        _ts("fetched_at", default_now=False),
        sa.Column("content_hash", sa.CHAR(length=64), nullable=False),
        sa.Column("object_key", sa.String(length=500), nullable=False),
        sa.Column("content_type", sa.String(length=100), nullable=False),
        sa.Column("size_bytes", sa.BigInteger(), nullable=False),
        sa.Column("diff_from", sa.Uuid(), nullable=True),
        sa.Column("changed", sa.Boolean(), server_default=sa.false(), nullable=False),
        _check(t, "content_hash_hex", "content_hash ~ '^[0-9a-f]{64}$'"),
        _check(t, "size_bytes_nonnegative", "size_bytes >= 0"),
        _fk(t, "source_id", "reg_sources", "RESTRICT"),
        _fk(t, "diff_from", "reg_snapshots"),
        _pk(t),
    )
    op.create_index("ix_reg_snapshots_source_fetched", t, ["source_id", sa.text("fetched_at DESC")])

    # ---------------------------------------------------------------- proposals and updates
    t = "pack_change_proposals"
    op.create_table(
        t,
        _id(),
        _ts("created_at"),
        _ts("updated_at"),
        sa.Column("version", sa.Integer(), server_default="1", nullable=False),
        sa.Column("pack", sa.String(length=8), nullable=False),
        sa.Column("kind", sa.String(length=16), nullable=False),
        sa.Column("target_key", sa.String(length=200), nullable=False),
        sa.Column("target_label", sa.String(length=300), nullable=False),
        sa.Column("value_type", sa.String(length=16), nullable=False),
        sa.Column("unit", sa.String(length=16), nullable=True),
        sa.Column("current_value", sa.Text(), nullable=True),
        sa.Column("proposed_value", sa.Text(), nullable=False),
        sa.Column("effective_from", sa.Date(), nullable=False),
        sa.Column("effective_to", sa.Date(), nullable=True),
        sa.Column("summary", sa.Text(), nullable=False),
        _jsonb("citations", "[]"),
        _jsonb("second_opinion", None),
        sa.Column(
            "status", sa.String(length=16), server_default=sa.text("'proposed'"), nullable=False
        ),
        sa.Column("source_id", sa.Uuid(), nullable=True),
        sa.Column("snapshot_id", sa.Uuid(), nullable=True),
        sa.Column("ai_run_id", sa.Uuid(), nullable=True),
        _ts("detected_at"),
        sa.Column("decided_by", sa.Uuid(), nullable=True),
        _ts("decided_at", default_now=False, nullable=True),
        sa.Column("decision_note", sa.Text(), nullable=True),
        sa.Column("superseded_by", sa.Uuid(), nullable=True),
        _check(t, "kind_valid", f"kind IN ({_in(PROPOSAL_KINDS)})"),
        _check(t, "value_type_valid", f"value_type IN ({_in(VALUE_TYPES)})"),
        _check(t, "status_valid", f"status IN ({_in(PROPOSAL_STATUSES)})"),
        _check(t, "effective_range", "effective_to IS NULL OR effective_to >= effective_from"),
        _fk(t, "source_id", "reg_sources"),
        _fk(t, "snapshot_id", "reg_snapshots"),
        _fk(t, "decided_by", "users"),
        _fk(t, "superseded_by", "pack_change_proposals"),
        _pk(t),
    )
    op.create_index("ix_pack_change_proposals_pack_status", t, ["pack", "status"])

    t = "pack_updates"
    op.create_table(
        t,
        _id(),
        _ts("created_at"),
        sa.Column("pack", sa.String(length=8), nullable=False),
        sa.Column("version", sa.String(length=40), nullable=False),
        _ts("applied_at", default_now=False),
        sa.Column(
            "proposal_ids",
            postgresql.ARRAY(sa.Uuid()),
            server_default=sa.text("'{}'"),
            nullable=False,
        ),
        sa.Column("summary", sa.Text(), nullable=False),
        _jsonb("sources", "[]"),
        sa.UniqueConstraint("pack", "version", name="uq_pack_updates_pack_version"),
        _pk(t),
    )

    t = "published_ai_metrics"
    op.create_table(
        t,
        _id(),
        _ts("created_at"),
        sa.Column("job", sa.String(length=80), nullable=False),
        sa.Column("period_start", sa.Date(), nullable=False),
        sa.Column("period_end", sa.Date(), nullable=False),
        sa.Column("n", sa.Integer(), nullable=False),
        sa.Column("rate", sa.Numeric(precision=6, scale=5), nullable=False),
        sa.Column("lower", sa.Numeric(precision=6, scale=5), nullable=False),
        sa.Column("upper", sa.Numeric(precision=6, scale=5), nullable=False),
        sa.Column("workspace_count", sa.Integer(), nullable=False),
        _ts("published_at"),
        _check(t, "period_range", "period_end >= period_start"),
        _check(t, "n_nonnegative", "n >= 0"),
        _check(t, "rate_unit", "rate BETWEEN 0 AND 1"),
        _check(t, "lower_unit", "lower BETWEEN 0 AND 1"),
        _check(t, "upper_unit", "upper BETWEEN 0 AND 1"),
        _check(t, "interval_order", "lower <= rate AND rate <= upper"),
        _check(t, "workspace_count_nonnegative", "workspace_count >= 0"),
        sa.UniqueConstraint(
            "job", "period_start", "period_end", name="uq_published_ai_metrics_job_period"
        ),
        _pk(t),
    )

    # ---------------------------------------------------------------- grants (no DELETE)
    for table in MAINTAINED:
        for statement in global_table_sql(table):
            op.execute(statement)
    for table in APPEND_ONLY:
        op.execute(f"GRANT SELECT, INSERT ON {table} TO {APP_ROLE}")


def downgrade() -> None:
    for table in DROP_ORDER:
        op.drop_table(table)
    # Tombstone, never delete: tenant-table rows (ai_runs) may carry the platform id.
    op.execute(f"UPDATE tenants SET status = 'deleted' WHERE id = '{PLATFORM_TENANT_ID}'")
    op.drop_index("uq_tenants_platform", table_name="tenants")
    op.drop_constraint(op.f("ck_tenants_platform_has_no_org"), "tenants", type_="check")
    op.drop_column("tenants", "is_platform")
