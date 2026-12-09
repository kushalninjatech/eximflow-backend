"""generated documents: out-of-date flag, changed paths, last check time

Revision ID: 0720
Revises: 0701
Create Date: 2026-12-10

Written by hand (ticket #649, ADR 0711).

`generated_documents` gains `out_of_date` (boolean, default false), `changed_fields` (the data
paths that differ from master data today, at most 50) and `staleness_checked_at`, plus a partial
index of the flagged rows per shipment. Existing rows start as not out of date.

Downgrade drops the index, the constraint and the columns (no row is deleted).
"""

from __future__ import annotations

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects import postgresql

revision: str = "0720"
down_revision: str | None = "0701"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None

TABLE = "generated_documents"
INDEX = "ix_generated_documents_out_of_date"
CHECK = "ck_generated_documents_changed_fields_max"


def upgrade() -> None:
    op.add_column(
        TABLE,
        sa.Column("out_of_date", sa.Boolean(), server_default=sa.text("false"), nullable=False),
    )
    op.add_column(
        TABLE,
        sa.Column(
            "changed_fields",
            postgresql.ARRAY(sa.String(length=200)),
            server_default=sa.text("'{}'"),
            nullable=False,
        ),
    )
    op.add_column(TABLE, sa.Column("staleness_checked_at", sa.DateTime(timezone=True)))
    op.create_check_constraint(CHECK, TABLE, "cardinality(changed_fields) <= 50")
    op.create_index(
        INDEX,
        TABLE,
        ["tenant_id", "shipment_id"],
        postgresql_where=sa.text("out_of_date"),
    )


def downgrade() -> None:
    op.drop_index(INDEX, table_name=TABLE)
    op.drop_constraint(CHECK, TABLE, type_="check")
    op.drop_column(TABLE, "staleness_checked_at")
    op.drop_column(TABLE, "changed_fields")
    op.drop_column(TABLE, "out_of_date")
