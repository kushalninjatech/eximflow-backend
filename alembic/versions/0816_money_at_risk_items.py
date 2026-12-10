"""money at risk items: what the nightly snapshot saw, and how each item ended

Revision ID: 0816
Revises: 0718
Create Date: 2026-12-11

Written by hand (ticket #661, ADR 0701).

- New tenant table `money_at_risk_items` (forced RLS): one row per money-at-risk item key the
  snapshot has seen (`first_*`/`last_*` amount and date) and, once the item is no longer produced,
  its resolution (`recovered`, `lost`, `cleared`) and the amount recovered. Items are computed on
  read from existing records; this table only keeps their history for the `recovered` figure.

The ticket reserved 0702; the orchestrator moved it to 0816 (s16 range). The chain is by
`down_revision`.

Downgrade drops the table.
"""

from __future__ import annotations

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

from app.db.rls import tenant_rls_sql

revision: str = "0816"
down_revision: str | None = "0718"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None

TABLE = "money_at_risk_items"
# Frozen copies of `MoneyAtRiskKind` and `MoneyAtRiskResolution`.
KINDS = (
    "incentive_unclaimed",
    "incentive_not_credited",
    "scrip_expiring",
    "proceeds_deadline",
    "ebrc_missing",
    "forward_cover_unused",
    "lc_presentation_closing",
)
RESOLUTIONS = ("recovered", "lost", "cleared")


def _in(values: tuple[str, ...]) -> str:
    return ", ".join(f"'{v}'" for v in values)


def _ck(name: str, sql: str) -> sa.CheckConstraint:
    return sa.CheckConstraint(sql, name=op.f(f"ck_{TABLE}_{name}"))


def upgrade() -> None:
    op.create_table(
        TABLE,
        sa.Column("item_key", sa.String(length=130), nullable=False),
        sa.Column("kind", sa.String(length=32), nullable=False),
        sa.Column("subject_type", sa.String(length=40), nullable=False),
        sa.Column("subject_id", sa.Uuid(), nullable=False),
        sa.Column("currency", sa.String(length=3), nullable=False),
        sa.Column("first_amount", sa.Numeric(18, 4), nullable=False),
        sa.Column("last_amount", sa.Numeric(18, 4), nullable=False),
        sa.Column("first_seen_on", sa.Date(), nullable=False),
        sa.Column("last_seen_on", sa.Date(), nullable=False),
        sa.Column("resolved_on", sa.Date(), nullable=True),
        sa.Column("resolution", sa.String(length=16), nullable=True),
        sa.Column("recovered_amount", sa.Numeric(18, 4), nullable=True),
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
        _ck("kind_valid", f"kind IN ({_in(KINDS)})"),
        _ck("resolution_valid", f"resolution IS NULL OR resolution IN ({_in(RESOLUTIONS)})"),
        _ck("currency_format", "currency ~ '^[A-Z]{3}$'"),
        _ck("first_amount_not_negative", "first_amount >= 0"),
        _ck("last_amount_not_negative", "last_amount >= 0"),
        _ck("resolution_dated", "(resolved_on IS NULL) = (resolution IS NULL)"),
        _ck("recovered_amount_only", "resolution = 'recovered' OR recovered_amount IS NULL"),
        sa.PrimaryKeyConstraint("id", name=op.f(f"pk_{TABLE}")),
    )
    op.create_index(op.f(f"ix_{TABLE}_tenant_id"), TABLE, ["tenant_id"], unique=False)
    op.create_index("uq_money_at_risk_items_key", TABLE, ["tenant_id", "item_key"], unique=True)
    op.create_index(
        "ix_money_at_risk_items_resolved", TABLE, ["tenant_id", "resolution", "resolved_on"]
    )
    for statement in tenant_rls_sql(TABLE):
        op.execute(statement)


def downgrade() -> None:
    op.drop_index("ix_money_at_risk_items_resolved", table_name=TABLE)
    op.drop_index("uq_money_at_risk_items_key", table_name=TABLE)
    op.drop_index(op.f(f"ix_{TABLE}_tenant_id"), table_name=TABLE)
    op.drop_table(TABLE)
