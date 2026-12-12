"""incentive claims: where the claimed amount came from (person or declaration)

Revision ID: 0733
Revises: 0708
Create Date: 2026-12-10

Written by hand (ticket #703, ADR 0104 amendment 2).

`incentive_claims` gains `claimed_amount_source` (`person` / `declaration`, NULL when there is no
claimed amount). A filed shipping bill fills a declaration-sourced amount and keeps it in step;
an amount a person entered is never overwritten. Every existing claimed amount was entered by a
person, so those rows become `person` (a data step over every tenant's rows, with FORCE RLS lifted
for it inside the migration's transaction, as 0593 does).

Downgrade drops the constraint and the column (no row is deleted).
"""

from __future__ import annotations

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

revision: str = "0733"
down_revision: str | None = "0708"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None

TABLE = "incentive_claims"
COLUMN = "claimed_amount_source"
CHECK = "ck_incentive_claims_claimed_amount_source_values"


def upgrade() -> None:
    op.add_column(TABLE, sa.Column(COLUMN, sa.String(length=16), nullable=True))
    # `op.f`: the name is final (the metadata's `ck_%(table_name)s_` convention is not re-applied).
    op.create_check_constraint(
        op.f(CHECK), TABLE, f"{COLUMN} IS NULL OR {COLUMN} IN ('person', 'declaration')"
    )
    op.execute(f"ALTER TABLE {TABLE} NO FORCE ROW LEVEL SECURITY")
    op.execute(f"UPDATE {TABLE} SET {COLUMN} = 'person' WHERE claimed_amount IS NOT NULL")
    op.execute(f"ALTER TABLE {TABLE} FORCE ROW LEVEL SECURITY")


def downgrade() -> None:
    op.drop_constraint(op.f(CHECK), TABLE, type_="check")
    op.drop_column(TABLE, COLUMN)
