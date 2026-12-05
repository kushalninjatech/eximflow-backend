"""export licence drawdowns: given back and recorded by hand

Revision ID: 0586
Revises: 0530
Create Date: 2026-12-05

Written by hand (#510, ADR 0455 §5). Three nullable columns on `export_licence_drawdowns`:
`reversed_by` (who gave the drawdown back by hand), `reversal_reason` (why) and `note` (why it was
recorded by hand), and CHECK `reason_needs_reversal`: a reason only on a reversed row. No
backfill: the clearance hook's past reversals keep nulls. RLS already covers the table; reversible.
"""

from __future__ import annotations

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

revision: str = "0586"
down_revision: str | None = "0530"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None

T = "export_licence_drawdowns"
CHECK = f"ck_{T}_reason_needs_reversal"


def upgrade() -> None:
    op.add_column(T, sa.Column("reversed_by", sa.Uuid(), nullable=True))
    op.add_column(T, sa.Column("reversal_reason", sa.Text(), nullable=True))
    op.add_column(T, sa.Column("note", sa.Text(), nullable=True))
    op.create_check_constraint(op.f(CHECK), T, "reversal_reason IS NULL OR reversed_at IS NOT NULL")


def downgrade() -> None:
    op.drop_constraint(op.f(CHECK), T, type_="check")
    op.drop_column(T, "note")
    op.drop_column(T, "reversal_reason")
    op.drop_column(T, "reversed_by")
