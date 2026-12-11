"""scrip sales: buyer, payment due date, money received and its receipts

Revision ID: 0845
Revises: 0835
Create Date: 2026-12-11

Written by hand (#868).

- `scrip_movements` (a `transfer` row is a sale) gains `buyer_party_id`, `payment_due_on`,
  `received_amount` and `payment_status`, with three CHECKs and two indexes. Transfers recorded
  before this migration are marked `not_tracked`: #315 kept the price as "received" with no date.
- New tenant table `scrip_sale_receipts` (forced RLS): the money received for a sale, optionally
  matched to a bank receipt in Payments; reversed with a reason, never deleted.

FORCE ROW LEVEL SECURITY hides rows even from the owner, so the backfill lifts it for its
statement inside this migration's transaction and puts it back. FKs point only from the new
columns/table to existing tables (no cycle).
"""

from __future__ import annotations

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

from app.db.rls import tenant_rls_sql

revision: str = "0845"
down_revision: str | None = "0835"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None

MONEY = sa.Numeric(precision=18, scale=4)
STATUSES = ("unpaid", "part_paid", "paid", "not_tracked")
TABLE = "scrip_sale_receipts"


def _unforced(table: str, *statements: str) -> None:
    op.execute(f"ALTER TABLE {table} NO FORCE ROW LEVEL SECURITY")
    for statement in statements:
        op.execute(statement)
    op.execute(f"ALTER TABLE {table} FORCE ROW LEVEL SECURITY")


def upgrade() -> None:
    op.add_column("scrip_movements", sa.Column("buyer_party_id", sa.Uuid(), nullable=True))
    op.add_column("scrip_movements", sa.Column("payment_due_on", sa.Date(), nullable=True))
    op.add_column(
        "scrip_movements",
        sa.Column("received_amount", MONEY, server_default=sa.text("0"), nullable=False),
    )
    op.add_column("scrip_movements", sa.Column("payment_status", sa.String(16), nullable=True))
    op.create_foreign_key(
        op.f("fk_scrip_movements_buyer_party_id_parties"),
        "scrip_movements",
        "parties",
        ["buyer_party_id"],
        ["id"],
        ondelete="RESTRICT",
    )
    # Transfers recorded by #315 have no due date and no receipts.
    _unforced(
        "scrip_movements",
        "UPDATE scrip_movements SET payment_status = 'not_tracked' WHERE kind = 'transfer'",
    )
    statuses = ", ".join(f"'{s}'" for s in STATUSES)
    for name, expr in (
        (
            "payment_status_valid",
            f"payment_status IS NULL OR payment_status IN ({statuses})",
        ),
        (
            "sale_payment_complete",
            "kind <> 'transfer' OR payment_status = 'not_tracked'"
            " OR (payment_status IS NOT NULL AND payment_due_on IS NOT NULL)",
        ),
        (
            "utilise_has_no_sale",
            "kind <> 'utilise' OR (payment_status IS NULL AND buyer_party_id IS NULL"
            " AND payment_due_on IS NULL AND received_amount = 0)",
        ),
        (
            "received_within_price",
            "received_amount >= 0 AND (price IS NULL OR received_amount <= price)",
        ),
    ):
        op.create_check_constraint(op.f(f"ck_scrip_movements_{name}"), "scrip_movements", expr)
    op.create_index("ix_scrip_movements_buyer", "scrip_movements", ["tenant_id", "buyer_party_id"])
    op.create_index(
        "ix_scrip_movements_sale_due",
        "scrip_movements",
        ["tenant_id", "payment_status", "payment_due_on"],
    )

    op.create_table(
        TABLE,
        sa.Column("scrip_id", sa.Uuid(), nullable=False),
        sa.Column("movement_id", sa.Uuid(), nullable=False),
        sa.Column("amount", MONEY, nullable=False),
        sa.Column("received_on", sa.Date(), nullable=False),
        sa.Column("payment_id", sa.Uuid(), nullable=True),
        sa.Column("reference", sa.String(length=120), nullable=True),
        sa.Column(
            "created_at",
            sa.DateTime(timezone=True),
            server_default=sa.text("now()"),
            nullable=False,
        ),
        sa.Column("created_by", sa.Uuid(), nullable=True),
        sa.Column("reversed_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("reversal_reason", sa.String(length=500), nullable=True),
        sa.Column("id", sa.Uuid(), nullable=False),
        sa.Column("tenant_id", sa.Uuid(), nullable=False),
        sa.CheckConstraint("amount > 0", name=op.f("ck_scrip_sale_receipts_amount_positive")),
        sa.CheckConstraint(
            "(reversed_at IS NULL) = (reversal_reason IS NULL)",
            name=op.f("ck_scrip_sale_receipts_reversal_has_reason"),
        ),
        sa.ForeignKeyConstraint(
            ["scrip_id"],
            ["scrips.id"],
            name=op.f("fk_scrip_sale_receipts_scrip_id_scrips"),
            ondelete="RESTRICT",
        ),
        sa.ForeignKeyConstraint(
            ["movement_id"],
            ["scrip_movements.id"],
            name=op.f("fk_scrip_sale_receipts_movement_id_scrip_movements"),
            ondelete="RESTRICT",
        ),
        sa.ForeignKeyConstraint(
            ["payment_id"],
            ["payments_received.id"],
            name=op.f("fk_scrip_sale_receipts_payment_id_payments_received"),
            ondelete="RESTRICT",
        ),
        sa.PrimaryKeyConstraint("id", name=op.f("pk_scrip_sale_receipts")),
    )
    op.create_index(op.f("ix_scrip_sale_receipts_tenant_id"), TABLE, ["tenant_id"])
    op.create_index(op.f("ix_scrip_sale_receipts_payment_id"), TABLE, ["payment_id"])
    op.create_index(
        "ix_scrip_sale_receipts_movement", TABLE, ["tenant_id", "movement_id", "created_at"]
    )
    for stmt in tenant_rls_sql(TABLE):
        op.execute(stmt)


def downgrade() -> None:
    op.drop_index("ix_scrip_sale_receipts_movement", table_name=TABLE)
    op.drop_index(op.f("ix_scrip_sale_receipts_payment_id"), table_name=TABLE)
    op.drop_index(op.f("ix_scrip_sale_receipts_tenant_id"), table_name=TABLE)
    op.drop_table(TABLE)

    op.drop_index("ix_scrip_movements_sale_due", table_name="scrip_movements")
    op.drop_index("ix_scrip_movements_buyer", table_name="scrip_movements")
    for name in (
        "received_within_price",
        "utilise_has_no_sale",
        "sale_payment_complete",
        "payment_status_valid",
    ):
        op.drop_constraint(op.f(f"ck_scrip_movements_{name}"), "scrip_movements", type_="check")
    op.drop_constraint(
        op.f("fk_scrip_movements_buyer_party_id_parties"), "scrip_movements", type_="foreignkey"
    )
    for column in ("payment_status", "received_amount", "payment_due_on", "buyer_party_id"):
        op.drop_column("scrip_movements", column)
