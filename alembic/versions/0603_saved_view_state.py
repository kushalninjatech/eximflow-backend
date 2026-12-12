"""saved view state: sort, visible columns and display hints on saved views

Revision ID: 0603
Revises: 0602
Create Date: 2026-12-08

Written by hand (#603, ADR 0111).

Three columns on `saved_views` (the table already has RLS; nothing changes there):

- `sort`: a column key, `-` prefix for descending (NULL = the report's default sort).
- `columns`: JSON array of column keys in display order (NULL = the report's default columns).
- `display`: opaque presentation hints the server stores and returns, `{}` by default.

The downgrade drops the three columns (no data to move, no foreign keys).
"""

from __future__ import annotations

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects import postgresql

revision: str = "0603"
down_revision: str | None = "0602"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    op.add_column("saved_views", sa.Column("sort", sa.String(length=40), nullable=True))
    op.add_column(
        "saved_views", sa.Column("columns", postgresql.JSONB(astext_type=sa.Text()), nullable=True)
    )
    op.add_column(
        "saved_views",
        sa.Column(
            "display",
            postgresql.JSONB(astext_type=sa.Text()),
            server_default=sa.text("'{}'::jsonb"),
            nullable=False,
        ),
    )


def downgrade() -> None:
    op.drop_column("saved_views", "display")
    op.drop_column("saved_views", "columns")
    op.drop_column("saved_views", "sort")
