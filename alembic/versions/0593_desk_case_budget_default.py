"""desk case AI budget: workspace default USD 5 → USD 0.50 a case a month

Revision ID: 0593
Revises: 0590
Create Date: 2026-12-08

Written by hand (owner decision 2026-12-08, ADR 0210 §8.2).

0122 gave `ai_workspace_settings.desk_case_budget_usd` a server default of 5, while ADR 0210 and
`DEFAULT_CASE_BUDGET_USD` (each desk case's own budget) say USD 0.50. The owner chose 0.50:

- the server default becomes 0.5000;
- settings rows still on the old default that nobody has saved (`desk_case_budget_usd = 5` and
  `updated_by IS NULL`) move to 0.5000. A value a person set stays.

The downgrade restores the server default of 5 and moves untouched 0.5000 rows back to 5.
"""

from __future__ import annotations

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

revision: str = "0593"
down_revision: str | None = "0590"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None

TABLE = "ai_workspace_settings"
COLUMN = "desk_case_budget_usd"
OLD = "5"
NEW = "0.5000"


def _unforced(*statements: str) -> None:
    """Statements over every tenant's rows: FORCE RLS hides them even from the owner, so it is
    lifted for these statements, inside the migration's transaction."""
    op.execute(f"ALTER TABLE {TABLE} NO FORCE ROW LEVEL SECURITY")
    for statement in statements:
        op.execute(statement)
    op.execute(f"ALTER TABLE {TABLE} FORCE ROW LEVEL SECURITY")


def _switch(old: str, new: str) -> None:
    op.alter_column(TABLE, COLUMN, server_default=sa.text(new))
    _unforced(f"UPDATE {TABLE} SET {COLUMN} = {new} WHERE {COLUMN} = {old} AND updated_by IS NULL")


def upgrade() -> None:
    _switch(OLD, NEW)


def downgrade() -> None:
    _switch(NEW, OLD)
