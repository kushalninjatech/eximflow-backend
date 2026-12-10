"""Platform insights: one global snapshot row per workspace per day (`ops_workspace_stats`)

Revision ID: 0706
Revises: 0707
Create Date: 2026-12-10

Written by hand (#708, ADR 0703).

- Global table `ops_workspace_stats` (no `tenant_id`, no RLS): the nightly collector computes the
  row inside the workspace's own tenant transaction and upserts it here in a system session; the
  `/ops/v1` insights routes read it. Counts, timestamps, ids, meter keys and amounts only.
- The app role gets SELECT, INSERT, UPDATE (upsert); no DELETE (a purge is a follow-up).

The downgrade drops the table.
"""

from __future__ import annotations

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects import postgresql

from app.db.rls import global_table_sql

revision: str = "0706"
down_revision: str | None = "0707"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None

TABLE = "ops_workspace_stats"
# The literals of `app.core.ai_credits.CreditState` (a migration imports no app constants).
CREDIT_STATES = ("not_metered", "ok", "low", "exhausted")


def _int(name: str) -> sa.Column[object]:
    return sa.Column(name, sa.Integer(), server_default=sa.text("0"), nullable=False)


def _credits(name: str, *, nullable: bool = False) -> sa.Column[object]:
    return sa.Column(
        name,
        sa.Numeric(precision=18, scale=4),
        server_default=None if nullable else sa.text("0"),
        nullable=nullable,
    )


def _ts(name: str) -> sa.Column[object]:
    return sa.Column(name, sa.DateTime(timezone=True), nullable=True)


def _jsonb(name: str) -> sa.Column[object]:
    return sa.Column(
        name,
        postgresql.JSONB(astext_type=sa.Text()),
        server_default=sa.text("'{}'::jsonb"),
        nullable=False,
    )


def upgrade() -> None:
    states = ", ".join(f"'{s}'" for s in CREDIT_STATES)
    op.create_table(
        TABLE,
        sa.Column("workspace_id", sa.Uuid(), nullable=False),
        sa.Column("day", sa.Date(), nullable=False),
        sa.Column("plan_code", sa.String(length=40), nullable=True),
        _int("members"),
        _int("active_members"),
        _int("active_members_7d"),
        _ts("last_active_at"),
        _int("ai_events"),
        _jsonb("events_by_family"),
        _jsonb("meters_mtd"),
        sa.Column(
            "cost_usd_mtd",
            sa.Numeric(precision=18, scale=8),
            server_default=sa.text("0"),
            nullable=False,
        ),
        sa.Column("credit_state", sa.String(length=16), nullable=False),
        _credits("credits_balance", nullable=True),
        _credits("credits_cycle_credited", nullable=True),
        _credits("credits_used_day"),
        _credits("credits_used_cycle"),
        _credits("credits_unfunded_day"),
        _credits("credits_unfunded_cycle"),
        _int("open_credit_requests"),
        _ts("first_party_at"),
        _ts("first_shipment_at"),
        _ts("first_document_issued_at"),
        _ts("first_ai_use_at"),
        _ts("first_approval_at"),
        sa.Column(
            "computed_at",
            sa.DateTime(timezone=True),
            server_default=sa.text("now()"),
            nullable=False,
        ),
        sa.CheckConstraint(
            f"credit_state IN ({states})", name=op.f(f"ck_{TABLE}_credit_state_valid")
        ),
        sa.CheckConstraint(
            "members >= 0 AND active_members >= 0 AND active_members_7d >= 0 AND ai_events >= 0"
            " AND open_credit_requests >= 0",
            name=op.f(f"ck_{TABLE}_counts_not_negative"),
        ),
        sa.CheckConstraint(
            "credits_used_day >= 0 AND credits_used_cycle >= 0 AND credits_unfunded_day >= 0"
            " AND credits_unfunded_cycle >= 0 AND cost_usd_mtd >= 0",
            name=op.f(f"ck_{TABLE}_amounts_not_negative"),
        ),
        sa.ForeignKeyConstraint(
            ["workspace_id"],
            ["tenants.id"],
            name=op.f(f"fk_{TABLE}_workspace_id_tenants"),
            ondelete="CASCADE",
        ),
        sa.PrimaryKeyConstraint("workspace_id", "day", name=op.f(f"pk_{TABLE}")),
    )
    op.create_index(f"ix_{TABLE}_day_workspace", TABLE, ["day", "workspace_id"])
    for statement in global_table_sql(TABLE):
        op.execute(statement)


def downgrade() -> None:
    op.drop_index(f"ix_{TABLE}_day_workspace", table_name=TABLE)
    op.drop_table(TABLE)
