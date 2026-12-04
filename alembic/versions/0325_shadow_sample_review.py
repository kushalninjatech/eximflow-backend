"""a reviewer's note on a shadow-mode sample

Revision ID: 0325
Revises: 0310
Create Date: 2026-12-04

Written by hand (ADR 0212, BM-203).

- `shadow_matches` gains `reviewed_at`, `reviewed_by` and `review_note` (all nullable). The table
  is an ordinary tenant table (only `shadow_runs` is partitioned), so the columns are added on it
  directly, as 0121 created it. Existing rows stay unreviewed; no data changes.

The downgrade drops the three columns (the notes go with them).
"""

from __future__ import annotations

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

revision: str = "0325"
down_revision: str | None = "0310"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    op.add_column(
        "shadow_matches", sa.Column("reviewed_at", sa.DateTime(timezone=True), nullable=True)
    )
    op.add_column("shadow_matches", sa.Column("reviewed_by", sa.Uuid(), nullable=True))
    op.add_column("shadow_matches", sa.Column("review_note", sa.Text(), nullable=True))


def downgrade() -> None:
    op.drop_column("shadow_matches", "review_note")
    op.drop_column("shadow_matches", "reviewed_by")
    op.drop_column("shadow_matches", "reviewed_at")
