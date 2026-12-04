"""shipment lineage: where a shipment was split from and what it was merged into

Revision ID: 0431
Revises: 0520
Create Date: 2026-12-04

ADR 0351. Splitting a shipment creates a new one that points back at its source
(`shipments.split_from_shipment_id`); merging cancels each source and points it at the shipment
it was folded into (`shipments.merged_into_shipment_id`). Both nullable, RESTRICT (shipments are
archived, never deleted), each with its own index. The table already has forced RLS. Reversible.
"""

from __future__ import annotations

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

revision: str = "0431"
down_revision: str | None = "0520"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None

TABLE = "shipments"
COLUMNS = ("split_from_shipment_id", "merged_into_shipment_id")


def upgrade() -> None:
    for column in COLUMNS:
        op.add_column(TABLE, sa.Column(column, sa.Uuid(), nullable=True))
        op.create_foreign_key(
            f"fk_{TABLE}_{column}_{TABLE}", TABLE, TABLE, [column], ["id"], ondelete="RESTRICT"
        )
        op.create_index(f"ix_{TABLE}_{column}", TABLE, [column])


def downgrade() -> None:
    for column in reversed(COLUMNS):
        op.drop_index(f"ix_{TABLE}_{column}", table_name=TABLE)
        op.drop_constraint(f"fk_{TABLE}_{column}_{TABLE}", TABLE, type_="foreignkey")
        op.drop_column(TABLE, column)
