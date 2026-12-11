"""origin trading parties: a worksheet records its exporting and importing countries

Revision ID: 0820
Revises: 0835
Create Date: 2026-12-11

Written by hand (ticket #739, ADR 0287 amendment).

`origin_worksheets` gains `exporting_country` and `importing_country` (ISO 3166-1 alpha-2, NULL),
each with a format CHECK. Agreements whose parties entered into force on different dates need both
to check the worksheet's validity start. No backfill: existing worksheets keep both null. The
table already has forced RLS (0358); no policy changes.

Downgrade drops the CHECKs, then the columns.
"""

from __future__ import annotations

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

revision: str = "0820"
down_revision: str | None = "0835"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None

TABLE = "origin_worksheets"
COLUMNS = ("exporting_country", "importing_country")


def upgrade() -> None:
    for column in COLUMNS:
        op.add_column(TABLE, sa.Column(column, sa.String(length=2), nullable=True))
        op.create_check_constraint(
            op.f(f"ck_{TABLE}_{column}_format"), TABLE, f"{column} ~ '^[A-Z]{{2}}$'"
        )


def downgrade() -> None:
    for column in reversed(COLUMNS):
        op.drop_constraint(op.f(f"ck_{TABLE}_{column}_format"), TABLE, type_="check")
    for column in reversed(COLUMNS):
        op.drop_column(TABLE, column)
