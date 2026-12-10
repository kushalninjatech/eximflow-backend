"""quotation source approval: a quotation created from an approved Purser draft links back to it

Revision ID: 0772
Revises: 0721
Create Date: 2026-12-10

Written by hand (ticket #632, ADR 0063 amendment).

- `quotations.source_approval_id` (uuid, NULL), FK `approvals.id` ON DELETE SET NULL: the approval
  a quotation was created from (Purser's drafted quotation, `change_buyer_commitment`).
- Partial unique index `uq_quotations_source_approval (tenant_id, source_approval_id)` where the
  link is set: one quotation per approval, so the outbox handler is idempotent even when an item
  runs twice at once (one insert fails, the retry finds the row).

Downgrade drops the index, FK and column (quotations are kept; the link is lost).
"""

from __future__ import annotations

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

revision: str = "0772"
down_revision: str | None = "0721"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None

TABLE = "quotations"
COLUMN = "source_approval_id"
FK = "fk_quotations_source_approval_id_approvals"
INDEX = "uq_quotations_source_approval"


def upgrade() -> None:
    op.add_column(TABLE, sa.Column(COLUMN, sa.Uuid(), nullable=True))
    op.create_foreign_key(op.f(FK), TABLE, "approvals", [COLUMN], ["id"], ondelete="SET NULL")
    op.create_index(
        INDEX,
        TABLE,
        ["tenant_id", COLUMN],
        unique=True,
        postgresql_where=sa.text(f"{COLUMN} IS NOT NULL"),
    )


def downgrade() -> None:
    op.drop_index(INDEX, table_name=TABLE)
    op.drop_constraint(op.f(FK), TABLE, type_="foreignkey")
    op.drop_column(TABLE, COLUMN)
