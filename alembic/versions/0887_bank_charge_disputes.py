"""bank charge disputes: the bank's answer (refunded/declined) on a receipt

Revision ID: 0887
Revises: 0874
Create Date: 2026-12-11

Written by hand (ticket #876, ADR 0701 section "#876 bank charge disputes").

- New tenant table `bank_charge_disputes` (forced RLS): the bank's answer to a request to refund
  bank charges above the agreed tariff on one receipt, `refunded` (an amount in the receipt's
  currency) or `declined`. Entity-scoped: `entity_id` is set from the receipt by the
  `set_entity_id` trigger (ADR 0130). One live answer per receipt (unique partial index).

Rows are archived, never deleted. The FK points only at existing tables (no cycle). Downgrade
drops the trigger, the indexes and the table.
"""

from __future__ import annotations

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

from app.db.rls import tenant_rls_sql

revision: str = "0887"
down_revision: str | None = "0874"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None

TABLE = "bank_charge_disputes"
UNIQUE_LIVE = "uq_bank_charge_disputes_payment_live"
TRIGGER = "trg_bank_charge_disputes_entity"
INDEXED = ("payment_id", "entity_id", "tenant_id")


def _ck(name: str, sql: str) -> sa.CheckConstraint:
    return sa.CheckConstraint(sql, name=op.f(f"ck_{TABLE}_{name}"))


def _fk(column: str, target: str) -> sa.ForeignKeyConstraint:
    return sa.ForeignKeyConstraint(
        [column], [f"{target}.id"], name=op.f(f"fk_{TABLE}_{column}_{target}"), ondelete="RESTRICT"
    )


def upgrade() -> None:
    op.create_table(
        TABLE,
        sa.Column("payment_id", sa.Uuid(), nullable=False),
        sa.Column("outcome", sa.String(length=16), nullable=False),
        sa.Column("currency", sa.String(length=3), nullable=False),
        sa.Column("refunded_amount", sa.Numeric(18, 4), nullable=True),
        sa.Column("answered_on", sa.Date(), nullable=False),
        sa.Column("bank_reference", sa.String(length=120), nullable=True),
        sa.Column("notes", sa.Text(), nullable=True),
        sa.Column("entity_id", sa.Uuid(), nullable=False),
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
        _ck("outcome_valid", "outcome IN ('refunded', 'declined')"),
        _ck("currency_format", "currency ~ '^[A-Z]{3}$'"),
        _ck(
            "refunded_amount_matches_outcome",
            "(outcome = 'refunded' AND refunded_amount IS NOT NULL AND refunded_amount > 0)"
            " OR (outcome = 'declined' AND refunded_amount IS NULL)",
        ),
        _fk("payment_id", "payments_received"),
        _fk("entity_id", "legal_entities"),
        sa.PrimaryKeyConstraint("id", name=op.f(f"pk_{TABLE}")),
    )
    for column in INDEXED:
        op.create_index(op.f(f"ix_{TABLE}_{column}"), TABLE, [column])
    op.create_index(
        UNIQUE_LIVE,
        TABLE,
        ["tenant_id", "payment_id"],
        unique=True,
        postgresql_where=sa.text("archived_at IS NULL"),
    )
    # The entity of the receipt (ADR 0130 §2), as 0874 does for bank charge tariffs.
    op.execute(
        f"CREATE TRIGGER {TRIGGER} BEFORE INSERT ON {TABLE} "
        "FOR EACH ROW EXECUTE FUNCTION set_entity_id('payments_received', 'payment_id')"
    )
    for statement in tenant_rls_sql(TABLE):
        op.execute(statement)


def downgrade() -> None:
    op.execute(f"DROP TRIGGER IF EXISTS {TRIGGER} ON {TABLE}")
    op.drop_index(UNIQUE_LIVE, table_name=TABLE)
    for column in INDEXED:
        op.drop_index(op.f(f"ix_{TABLE}_{column}"), table_name=TABLE)
    op.drop_table(TABLE)
