"""export licence drawdowns: who wrote each one

Revision ID: 0583
Revises: 0582
Create Date: 2026-12-05

Written by hand (#500, ADR 0455). One column on the existing `export_licence_drawdowns` table:
`source` VARCHAR(16) NOT NULL DEFAULT 'manual', checked to `clearance` or `manual`. The customs
clearance hook (#116) writes `clearance` and gives back only those rows when a declaration is
cancelled; a row of unknown origin is `manual` and is never given back by the hook.

Backfill: the rows with a shipment line are exactly what the hook wrote until now (its reversal
took those), so they become `clearance`. RLS already covers the table; reversible.
"""

from __future__ import annotations

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

revision: str = "0583"
down_revision: str | None = "0582"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None

T = "export_licence_drawdowns"
CHECK = f"ck_{T}_source_known"


def upgrade() -> None:
    op.add_column(
        T,
        sa.Column(
            "source",
            sa.String(length=16),
            nullable=False,
            server_default=sa.text("'manual'"),
        ),
    )
    op.execute(f"UPDATE {T} SET source = 'clearance' WHERE shipment_line_id IS NOT NULL")
    op.create_check_constraint(op.f(CHECK), T, "source IN ('clearance', 'manual')")


def downgrade() -> None:
    op.drop_constraint(op.f(CHECK), T, type_="check")
    op.drop_column(T, "source")
