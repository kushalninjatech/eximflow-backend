"""AI credit policy: platform settings, per-workspace overrides, operator rate rows

Revision ID: 0791
Revises: 0435
Create Date: 2026-12-10

Written by hand (ticket #741, ADR 0760).

- `platform_settings`: global table (no `tenant_id`, no RLS), one JSON value per key; the app role
  may SELECT, INSERT, UPDATE (`global_table_sql`). Holds the platform AI credit policy (key
  `ai_credit_policy`) and #713's sign-up switch. Nothing is seeded: no row = the code default.
- `ai_credit_policy_overrides`: tenant table, FORCE RLS (`tenant_rls_sql`), one row per workspace,
  every policy column nullable (NULL = inherit the platform default).
- `ai_credit_rates`: the app role gains INSERT (only), so operators add rate rows from `/ops`; a
  trigger refuses an app-role row that starts more than a minute in the past, so past debits never
  change (ADR 0702 §1). The migration role (seed, `scripts/ai_credits.py set-rate`) is unaffected.

Downgrade drops the trigger and its function, revokes INSERT and drops both tables.
"""

from __future__ import annotations

from collections.abc import Sequence
from datetime import datetime

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects import postgresql

from app.db.rls import APP_ROLE, global_table_sql, tenant_rls_sql

revision: str = "0791"
down_revision: str | None = "0435"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None

SETTINGS = "platform_settings"
OVERRIDES = "ai_credit_policy_overrides"
RATES = "ai_credit_rates"
TRIGGER = "ai_credit_rates_not_retroactive"
# Frozen copy of `app.core.ai_credit_policy.AtZeroMode`.
AT_ZERO = ("continue_and_alert", "pause")

_NOT_RETROACTIVE_FN = f"""
CREATE OR REPLACE FUNCTION {TRIGGER}() RETURNS trigger
LANGUAGE plpgsql SET search_path = public, pg_temp AS $fn$
BEGIN
  IF current_user = '{APP_ROLE}' AND NEW.effective_from < now() - interval '1 minute' THEN
    RAISE EXCEPTION 'ai_credit_rates: effective_from in the past'
      USING ERRCODE = 'check_violation';
  END IF;
  RETURN NEW;
END
$fn$
"""


def _now(name: str) -> sa.Column[datetime]:
    return sa.Column(
        name, sa.DateTime(timezone=True), server_default=sa.text("now()"), nullable=False
    )


def _ck(table: str, name: str, sql: str) -> sa.CheckConstraint:
    return sa.CheckConstraint(sql, name=op.f(f"ck_{table}_{name}"))


def _updated_by(table: str) -> tuple[sa.Column[object], sa.ForeignKeyConstraint]:
    return (
        sa.Column("updated_by", sa.Uuid(), nullable=True),
        sa.ForeignKeyConstraint(
            ["updated_by"],
            ["users.id"],
            name=op.f(f"fk_{table}_updated_by_users"),
            ondelete="SET NULL",
        ),
    )


def upgrade() -> None:
    op.create_table(
        SETTINGS,
        sa.Column("key", sa.String(length=80), nullable=False),
        sa.Column("value", postgresql.JSONB(astext_type=sa.Text()), nullable=False),
        _now("updated_at"),
        *_updated_by(SETTINGS),
        sa.PrimaryKeyConstraint("key", name=op.f(f"pk_{SETTINGS}")),
        _ck(SETTINGS, "key_format", "key ~ '^[a-z0-9_]+$'"),
    )
    for stmt in global_table_sql(SETTINGS):
        op.execute(stmt)

    at_zero = ", ".join(f"'{v}'" for v in AT_ZERO)
    op.create_table(
        OVERRIDES,
        sa.Column("tenant_id", sa.Uuid(), nullable=False),
        sa.Column("monthly_grant", sa.Numeric(18, 4), nullable=True),
        sa.Column("rollover", sa.Boolean(), nullable=True),
        sa.Column("at_zero", sa.String(length=30), nullable=True),
        sa.Column("runaway_multiple", sa.Numeric(8, 2), nullable=True),
        sa.Column("low_ratio", sa.Numeric(5, 4), nullable=True),
        sa.Column("note", sa.String(length=500), nullable=True),
        sa.Column("id", sa.Uuid(), nullable=False),
        _now("created_at"),
        _now("updated_at"),
        *_updated_by(OVERRIDES),
        sa.Column("version", sa.Integer(), server_default=sa.text("1"), nullable=False),
        sa.PrimaryKeyConstraint("id", name=op.f(f"pk_{OVERRIDES}")),
        sa.ForeignKeyConstraint(
            ["tenant_id"],
            ["tenants.id"],
            name=op.f(f"fk_{OVERRIDES}_tenant_id_tenants"),
            ondelete="CASCADE",
        ),
        sa.UniqueConstraint("tenant_id", name=op.f(f"uq_{OVERRIDES}_tenant_id")),
        _ck(
            OVERRIDES,
            "monthly_grant_range",
            "monthly_grant IS NULL OR (monthly_grant >= 0 AND monthly_grant <= 1000000)",
        ),
        _ck(OVERRIDES, "at_zero_valid", f"at_zero IS NULL OR at_zero IN ({at_zero})"),
        _ck(
            OVERRIDES,
            "runaway_multiple_range",
            "runaway_multiple IS NULL OR (runaway_multiple >= 1 AND runaway_multiple <= 1000)",
        ),
        _ck(
            OVERRIDES, "low_ratio_range", "low_ratio IS NULL OR (low_ratio >= 0 AND low_ratio < 1)"
        ),
    )
    op.create_index(op.f(f"ix_{OVERRIDES}_tenant_id"), OVERRIDES, ["tenant_id"])
    for stmt in tenant_rls_sql(OVERRIDES):
        op.execute(stmt)

    # Operators add rate rows (never UPDATE or DELETE): effective now or later, never the past.
    op.execute(f"GRANT INSERT ON {RATES} TO {APP_ROLE}")
    op.execute(_NOT_RETROACTIVE_FN)
    op.execute(
        f"CREATE TRIGGER {TRIGGER} BEFORE INSERT ON {RATES} "
        f"FOR EACH ROW EXECUTE FUNCTION {TRIGGER}()"
    )


def downgrade() -> None:
    op.execute(f"DROP TRIGGER IF EXISTS {TRIGGER} ON {RATES}")
    op.execute(f"DROP FUNCTION IF EXISTS {TRIGGER}()")
    op.execute(f"REVOKE INSERT ON {RATES} FROM {APP_ROLE}")
    op.drop_index(op.f(f"ix_{OVERRIDES}_tenant_id"), table_name=OVERRIDES)
    op.drop_table(OVERRIDES)
    op.drop_table(SETTINGS)
