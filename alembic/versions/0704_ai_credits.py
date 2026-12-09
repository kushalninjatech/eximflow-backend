"""AI credits: rate card (global), accounts, ledger entries and requests (tenant)

Revision ID: 0704
Revises: 0730
Create Date: 2026-12-09

Written by hand (ticket #706, ADR 0702).

- `ai_credit_rates`: global reference data (no `tenant_id`), the app role reads only
  (`reference_table_sql`, like `billing_plans` in 0570). Seeded with the default rate card from
  2026-12-01 (1 credit is about INR 1 of internal cost).
- `ai_credit_accounts`, `ai_credit_requests`: tenant tables, FORCE RLS (`tenant_rls_sql`).
- `ai_credit_entries`: tenant table, FORCE RLS, append-only: after `tenant_rls_sql` the app role
  loses UPDATE, and a trigger refuses DELETE except inside a workspace purge (the transaction sets
  `app.tenant_purge` to the row's tenant, ADR 0068, as the 0031 freeze triggers do).

Downgrade drops the four tables.
"""

from __future__ import annotations

from collections.abc import Sequence
from datetime import UTC, datetime
from decimal import Decimal

import sqlalchemy as sa
from alembic import op

from app.core.ids import new_id
from app.db.rls import APP_ROLE, reference_table_sql, tenant_rls_sql

revision: str = "0704"
down_revision: str | None = "0730"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None

# Frozen copies of the StrEnums in app/core/ai_usage.py and app/core/ai_credits.py.
METERS = (
    "document_pages_read",
    "messages_analysed",
    "ai_drafts",
    "autonomous_actions",
    "assistant_questions",
    "voice_minutes",
    "ai_managed_records",
    "external_agent_calls",
    "tracked_containers",
)
KINDS = ("grant", "top_up", "usage", "adjustment", "expiry")
STATUSES = ("open", "granted", "declined")

SEED_EFFECTIVE_FROM = datetime(2026, 12, 1, tzinfo=UTC)
SEED_NOTE = "Seeded default: 1 credit ≈ INR 1 internal cost"
# (meter, credits per unit): equal to `app.core.ai_credits.DEFAULT_RATES` (a test checks).
SEED_RATES = (
    ("document_pages_read", "1"),
    ("messages_analysed", "0.5"),
    ("ai_drafts", "2"),
    ("autonomous_actions", "0.5"),
    ("assistant_questions", "2"),
    ("voice_minutes", "1"),
    ("ai_managed_records", "10"),
    ("external_agent_calls", "0.5"),
    ("tracked_containers", "20"),
)

TENANT_TABLES = ("ai_credit_accounts", "ai_credit_requests", "ai_credit_entries")
APPEND_ONLY = "ai_credit_entries"
_APPEND_ONLY_FN = """
CREATE OR REPLACE FUNCTION ai_credit_entries_append_only() RETURNS trigger
LANGUAGE plpgsql SET search_path = public, pg_temp AS $fn$
BEGIN
  IF current_setting('app.tenant_purge', true) = OLD.tenant_id::text THEN
    RETURN OLD;  -- workspace deletion (ADR 0068)
  END IF;
  RAISE EXCEPTION 'AI credit entries are append-only'
    USING ERRCODE = 'insufficient_privilege';
END
$fn$
"""
# Drop order: entries reference requests.
TABLES = ("ai_credit_entries", "ai_credit_requests", "ai_credit_accounts", "ai_credit_rates")

AMOUNT = sa.Numeric(18, 4)


def _in(values: Sequence[str]) -> str:
    return ", ".join(f"'{v}'" for v in values)


def _ck(table: str, name: str, sql: str) -> sa.CheckConstraint:
    return sa.CheckConstraint(sql, name=op.f(f"ck_{table}_{name}"))


def _now(name: str) -> sa.Column[datetime]:
    return sa.Column(
        name, sa.DateTime(timezone=True), server_default=sa.text("now()"), nullable=False
    )


def _create_tables() -> None:
    op.create_table(
        "ai_credit_rates",
        sa.Column("id", sa.Uuid(), nullable=False),
        sa.Column("meter", sa.String(length=40), nullable=False),
        sa.Column("credits_per_unit", AMOUNT, nullable=False),
        sa.Column("effective_from", sa.DateTime(timezone=True), nullable=False),
        sa.Column("note", sa.String(length=500), nullable=True),
        _now("created_at"),
        sa.PrimaryKeyConstraint("id", name=op.f("pk_ai_credit_rates")),
        sa.UniqueConstraint("meter", "effective_from", name=op.f("uq_ai_credit_rates_meter")),
        _ck("ai_credit_rates", "meter_valid", f"meter IN ({_in(METERS)})"),
        _ck("ai_credit_rates", "credits_per_unit_not_negative", "credits_per_unit >= 0"),
    )

    op.create_table(
        "ai_credit_accounts",
        sa.Column("tenant_id", sa.Uuid(), nullable=False),
        sa.Column("balance", AMOUNT, server_default=sa.text("0"), nullable=False),
        sa.Column("cycle_started_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("cycle_credited", AMOUNT, server_default=sa.text("0"), nullable=False),
        sa.Column("low_notified_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("exhausted_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("id", sa.Uuid(), nullable=False),
        _now("created_at"),
        _now("updated_at"),
        sa.Column("version", sa.Integer(), server_default=sa.text("1"), nullable=False),
        sa.PrimaryKeyConstraint("id", name=op.f("pk_ai_credit_accounts")),
        sa.UniqueConstraint("tenant_id", name=op.f("uq_ai_credit_accounts_tenant_id")),
        _ck("ai_credit_accounts", "balance_not_negative", "balance >= 0"),
        _ck("ai_credit_accounts", "cycle_credited_not_negative", "cycle_credited >= 0"),
    )
    op.create_index(op.f("ix_ai_credit_accounts_tenant_id"), "ai_credit_accounts", ["tenant_id"])

    op.create_table(
        "ai_credit_requests",
        sa.Column("tenant_id", sa.Uuid(), nullable=False),
        sa.Column("reference", sa.String(length=16), nullable=False),
        sa.Column("status", sa.String(length=12), server_default=sa.text("'open'"), nullable=False),
        sa.Column("reason", sa.String(length=500), nullable=False),
        sa.Column("balance_at_request", AMOUNT, nullable=False),
        sa.Column("resolved_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("resolved_by_label", sa.String(length=120), nullable=True),
        sa.Column("resolution_note", sa.String(length=500), nullable=True),
        sa.Column("granted_amount", AMOUNT, nullable=True),
        sa.Column("id", sa.Uuid(), nullable=False),
        _now("created_at"),
        _now("updated_at"),
        sa.Column("created_by", sa.Uuid(), nullable=True),
        sa.Column("updated_by", sa.Uuid(), nullable=True),
        sa.Column("version", sa.Integer(), server_default=sa.text("1"), nullable=False),
        sa.PrimaryKeyConstraint("id", name=op.f("pk_ai_credit_requests")),
        sa.UniqueConstraint("tenant_id", "reference", name=op.f("uq_ai_credit_requests_tenant_id")),
        _ck("ai_credit_requests", "status_valid", f"status IN ({_in(STATUSES)})"),
        _ck(
            "ai_credit_requests",
            "granted_amount_positive",
            "granted_amount IS NULL OR granted_amount > 0",
        ),
    )
    op.create_index(op.f("ix_ai_credit_requests_tenant_id"), "ai_credit_requests", ["tenant_id"])
    op.create_index(
        "uq_ai_credit_requests_open",
        "ai_credit_requests",
        ["tenant_id"],
        unique=True,
        postgresql_where=sa.text("status = 'open'"),
    )

    op.create_table(
        "ai_credit_entries",
        sa.Column("id", sa.Uuid(), nullable=False),
        sa.Column("tenant_id", sa.Uuid(), nullable=False),
        _now("created_at"),
        sa.Column("kind", sa.String(length=20), nullable=False),
        sa.Column("amount", AMOUNT, nullable=False),
        sa.Column("balance_after", AMOUNT, nullable=False),
        sa.Column("unfunded", AMOUNT, server_default=sa.text("0"), nullable=False),
        sa.Column("meter", sa.String(length=40), nullable=True),
        sa.Column("quantity", AMOUNT, nullable=True),
        sa.Column("credits_per_unit", AMOUNT, nullable=True),
        sa.Column("feature", sa.String(length=40), nullable=True),
        sa.Column("usage_event_id", sa.Uuid(), nullable=True),
        sa.Column("credit_request_id", sa.Uuid(), nullable=True),
        sa.Column("source_key", sa.String(length=200), nullable=False),
        sa.Column("reason", sa.String(length=500), nullable=True),
        sa.Column("actor_type", sa.String(length=16), nullable=False),
        sa.Column("actor_id", sa.Uuid(), nullable=True),
        sa.Column("actor_label", sa.String(length=120), nullable=True),
        sa.PrimaryKeyConstraint("id", name=op.f("pk_ai_credit_entries")),
        sa.ForeignKeyConstraint(
            ["credit_request_id"],
            ["ai_credit_requests.id"],
            name=op.f("fk_ai_credit_entries_credit_request_id_ai_credit_requests"),
            ondelete="SET NULL",
        ),
        sa.UniqueConstraint("tenant_id", "source_key", name=op.f("uq_ai_credit_entries_tenant_id")),
        _ck("ai_credit_entries", "kind_valid", f"kind IN ({_in(KINDS)})"),
        _ck("ai_credit_entries", "meter_valid", f"meter IS NULL OR meter IN ({_in(METERS)})"),
        _ck(
            "ai_credit_entries",
            "amount_sign",
            "(kind IN ('grant', 'top_up') AND amount > 0)"
            " OR (kind IN ('usage', 'expiry') AND amount <= 0)"
            " OR (kind = 'adjustment' AND amount <> 0)",
        ),
        _ck("ai_credit_entries", "balance_after_not_negative", "balance_after >= 0"),
        _ck("ai_credit_entries", "unfunded_not_negative", "unfunded >= 0"),
    )
    op.create_index(op.f("ix_ai_credit_entries_tenant_id"), "ai_credit_entries", ["tenant_id"])
    op.create_index(
        "ix_ai_credit_entries_tenant_created",
        "ai_credit_entries",
        ["tenant_id", sa.text("created_at DESC")],
    )
    op.create_index(
        "ix_ai_credit_entries_tenant_kind_created",
        "ai_credit_entries",
        ["tenant_id", "kind", "created_at"],
    )


def _seed() -> None:
    rates = sa.table(
        "ai_credit_rates",
        sa.column("id", sa.Uuid),
        sa.column("meter", sa.String),
        sa.column("credits_per_unit", AMOUNT),
        sa.column("effective_from", sa.DateTime(timezone=True)),
        sa.column("note", sa.String),
    )
    op.bulk_insert(
        rates,
        [
            {
                "id": new_id(),
                "meter": meter,
                "credits_per_unit": Decimal(rate),
                "effective_from": SEED_EFFECTIVE_FROM,
                "note": SEED_NOTE,
            }
            for meter, rate in SEED_RATES
        ],
    )


def upgrade() -> None:
    _create_tables()
    for stmt in reference_table_sql("ai_credit_rates"):
        op.execute(stmt)
    for table in TENANT_TABLES:
        for stmt in tenant_rls_sql(table):
            op.execute(stmt)
    # The ledger is append-only: no UPDATE for the app role, and DELETE only while the workspace
    # itself is purged (workspace deletion deletes every tenant table's rows, ADR 0068).
    op.execute(f"REVOKE UPDATE ON {APPEND_ONLY} FROM {APP_ROLE}")
    op.execute(_APPEND_ONLY_FN)
    op.execute(
        f"CREATE TRIGGER {APPEND_ONLY}_append_only BEFORE DELETE ON {APPEND_ONLY} "
        "FOR EACH ROW EXECUTE FUNCTION ai_credit_entries_append_only()"
    )
    _seed()


def downgrade() -> None:
    for table in TABLES:
        op.drop_table(table)
    op.execute("DROP FUNCTION IF EXISTS ai_credit_entries_append_only()")
