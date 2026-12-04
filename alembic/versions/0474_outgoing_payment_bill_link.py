"""outgoing payments: link to the supplier bill they settle

Revision ID: 0474
Revises: 0430
Create Date: 2026-12-04

ADR 0372 (extends ADR 0122 §1). A payment out may name the supplier bill it pays:
`outgoing_payments.vendor_bill_id` (nullable, RESTRICT), indexed `(tenant_id, vendor_bill_id)`.
Recording the payment settles the bill; cancelling a recorded one reverses it. The free-text
`bill_reference` stays as it is. The table already has forced RLS (migration 0062).
"""

from __future__ import annotations

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

revision: str = "0474"
down_revision: str | None = "0430"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None

TABLE = "outgoing_payments"
FK = "fk_outgoing_payments_vendor_bill_id_vendor_bills"
INDEX = "ix_outgoing_payments_vendor_bill"


def upgrade() -> None:
    op.add_column(TABLE, sa.Column("vendor_bill_id", sa.Uuid(), nullable=True))
    op.create_foreign_key(
        FK, TABLE, "vendor_bills", ["vendor_bill_id"], ["id"], ondelete="RESTRICT"
    )
    op.create_index(INDEX, TABLE, ["tenant_id", "vendor_bill_id"])


def downgrade() -> None:
    op.drop_index(INDEX, table_name=TABLE)
    op.drop_constraint(FK, TABLE, type_="foreignkey")
    op.drop_column(TABLE, "vendor_bill_id")
