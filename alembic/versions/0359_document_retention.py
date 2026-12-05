"""documents: retention basis and assumed start (retention per record type)

Revision ID: 0359
Revises: 0560
Create Date: 2026-12-06

Written by hand (#73, ADR 0282). When a workspace deletion is requested, every statutory document
gets its `retain_until` (column since 0031) from the longest applicable pack retention rule, and
now also:

- `retention_basis` varchar(120), null: the rule that decided it (`IN:BOOKS_OF_ACCOUNT`,
  `EU:ACCOUNTING_VOUCHERS:DE`) or `default`;
- `retention_start_assumed` boolean not null default false: the rule's start event could not be
  computed from the product's data, so the start was assumed (ADR 0282 "Start events").

No new table, so no RLS change. Reversible: the downgrade drops both columns.
"""

from __future__ import annotations

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

revision: str = "0359"
down_revision: str | None = "0560"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    op.add_column("documents", sa.Column("retention_basis", sa.String(120), nullable=True))
    op.add_column(
        "documents",
        sa.Column(
            "retention_start_assumed",
            sa.Boolean(),
            nullable=False,
            server_default=sa.text("false"),
        ),
    )


def downgrade() -> None:
    op.drop_column("documents", "retention_start_assumed")
    op.drop_column("documents", "retention_basis")
