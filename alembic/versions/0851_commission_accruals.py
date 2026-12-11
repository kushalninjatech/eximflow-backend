"""commission accruals and the purpose of a payment out

Revision ID: 0851
Revises: 0850
Create Date: 2026-12-11

Written by hand (ADR 0411, #260).

- New tenant table (forced RLS): `commission_accruals`, one row per earning event, unique per
  (agreement, source event, source reference) so a redelivered event never accrues twice.
- `outgoing_payments` gains the nullable `purpose` (CHECK: null or `commission`): a payment that
  settles a sales representative's accruals says so. Existing rows keep null.
"""

from __future__ import annotations

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

from app.db.rls import tenant_rls_sql

revision: str = "0851"
down_revision: str | None = "0850"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None

TABLE = "commission_accruals"
STATUSES = ("accrued", "in_settlement", "settled", "reversed")


def _listed(values: Sequence[str]) -> str:
    return ", ".join(f"'{v}'" for v in values)


def upgrade() -> None:
    op.add_column("outgoing_payments", sa.Column("purpose", sa.String(length=24), nullable=True))
    op.create_check_constraint(
        op.f("ck_outgoing_payments_purpose_valid"),
        "outgoing_payments",
        "purpose IS NULL OR purpose IN ('commission')",
    )

    op.create_table(
        TABLE,
        sa.Column("agreement_id", sa.Uuid(), nullable=False),
        sa.Column("agent_id", sa.Uuid(), nullable=False),
        sa.Column("sales_order_id", sa.Uuid(), nullable=False),
        sa.Column("invoice_id", sa.Uuid(), nullable=False),
        sa.Column("source_event", sa.String(length=64), nullable=False),
        sa.Column("source_ref", sa.Uuid(), nullable=False),
        sa.Column("basis_amount", sa.Numeric(precision=18, scale=4), nullable=False),
        sa.Column("amount", sa.Numeric(precision=18, scale=4), nullable=False),
        sa.Column("currency", sa.CHAR(length=3), nullable=False),
        sa.Column("status", sa.String(length=16), nullable=False),
        sa.Column("outgoing_payment_id", sa.Uuid(), nullable=True),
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
            f"status IN ({_listed(STATUSES)})", name=op.f("ck_commission_accruals_status_valid")
        ),
        sa.CheckConstraint(
            "currency ~ '^[A-Z]{3}$'", name=op.f("ck_commission_accruals_currency_format")
        ),
        sa.CheckConstraint(
            "(status IN ('in_settlement', 'settled')) = (outgoing_payment_id IS NOT NULL)",
            name=op.f("ck_commission_accruals_payment_when_settling"),
        ),
        sa.ForeignKeyConstraint(
            ["agreement_id"],
            ["commission_agreements.id"],
            name=op.f("fk_commission_accruals_agreement_id_commission_agreements"),
            ondelete="RESTRICT",
        ),
        sa.ForeignKeyConstraint(
            ["agent_id"],
            ["parties.id"],
            name=op.f("fk_commission_accruals_agent_id_parties"),
            ondelete="RESTRICT",
        ),
        sa.ForeignKeyConstraint(
            ["sales_order_id"],
            ["sales_orders.id"],
            name=op.f("fk_commission_accruals_sales_order_id_sales_orders"),
            ondelete="RESTRICT",
        ),
        sa.ForeignKeyConstraint(
            ["invoice_id"],
            ["invoices.id"],
            name=op.f("fk_commission_accruals_invoice_id_invoices"),
            ondelete="RESTRICT",
        ),
        sa.ForeignKeyConstraint(
            ["outgoing_payment_id"],
            ["outgoing_payments.id"],
            name=op.f("fk_commission_accruals_outgoing_payment_id_outgoing_payments"),
            ondelete="RESTRICT",
        ),
        sa.PrimaryKeyConstraint("id", name=op.f("pk_commission_accruals")),
    )
    op.create_index(op.f("ix_commission_accruals_tenant_id"), TABLE, ["tenant_id"])
    op.create_index(op.f("ix_commission_accruals_agreement_id"), TABLE, ["agreement_id"])
    op.create_index(op.f("ix_commission_accruals_invoice_id"), TABLE, ["invoice_id"])
    op.create_index(
        op.f("ix_commission_accruals_outgoing_payment_id"), TABLE, ["outgoing_payment_id"]
    )
    op.create_index(
        "uq_commission_accruals_source",
        TABLE,
        ["agreement_id", "source_event", "source_ref"],
        unique=True,
    )
    op.create_index("ix_commission_accruals_agent", TABLE, ["tenant_id", "agent_id", "status"])
    op.create_index("ix_commission_accruals_order", TABLE, ["tenant_id", "sales_order_id"])
    for stmt in tenant_rls_sql(TABLE):
        op.execute(stmt)


def downgrade() -> None:
    op.drop_table(TABLE)
    op.drop_constraint(
        op.f("ck_outgoing_payments_purpose_valid"), "outgoing_payments", type_="check"
    )
    op.drop_column("outgoing_payments", "purpose")
