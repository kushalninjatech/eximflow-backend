"""alert states: the kind CHECK gains proceeds_caution_risk

Revision ID: 0886
Revises: 0901
Create Date: 2026-12-12

Written by hand (ticket #885).

- `alert_states.kind` gains `proceeds_caution_risk` (unrealised export proceeds near the
  regulator's limit). The CHECK is read from the catalog and extended, so it composes with other
  migrations that add kinds in either order. The helpers are copied from 0700 (never imported).

Downgrade deletes the `alert_states` rows of the kind (a snooze or assignment of such an alert)
and shrinks the CHECK. No table is created; reversible.
"""

from __future__ import annotations

import re
from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

revision: str = "0886"
down_revision: str | None = "0901"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None

TABLE = "alert_states"
ADDED_KINDS = ("proceeds_caution_risk",)


def _name(table: str, column: str) -> str:
    return f"ck_{table}_{column}_valid"


def _live_values(table: str, column: str) -> list[str]:
    """The values the column's CHECK allows today (whatever migrations ran before)."""
    definition = (
        op.get_bind()
        .execute(
            sa.text(
                "SELECT pg_get_constraintdef(oid) FROM pg_constraint "
                "WHERE conname = :name AND conrelid = CAST(:table AS regclass)"
            ),
            {"name": _name(table, column), "table": table},
        )
        .scalar_one()
    )
    return list(dict.fromkeys(re.findall(r"'([^']+)'", str(definition))))


def _set(table: str, column: str, values: Sequence[str]) -> None:
    allowed = ", ".join(f"'{v}'" for v in values)
    op.execute(f"ALTER TABLE {table} DROP CONSTRAINT IF EXISTS {_name(table, column)}")
    op.execute(
        f"ALTER TABLE {table} ADD CONSTRAINT {_name(table, column)} CHECK ({column} IN ({allowed}))"
    )


def _extend(table: str, column: str, *added: str) -> None:
    current = _live_values(table, column)
    _set(table, column, [*current, *(v for v in added if v not in current)])


def _shrink(table: str, column: str, *removed: str) -> None:
    _set(table, column, [v for v in _live_values(table, column) if v not in removed])


def _unforced(table: str, *statements: str) -> None:
    """Statements over every tenant's rows: FORCE RLS hides them even from the owner, so it is
    lifted for these statements, inside the migration's transaction."""
    op.execute(f"ALTER TABLE {table} NO FORCE ROW LEVEL SECURITY")
    for statement in statements:
        op.execute(statement)
    op.execute(f"ALTER TABLE {table} FORCE ROW LEVEL SECURITY")


def upgrade() -> None:
    _extend(TABLE, "kind", *ADDED_KINDS)


def downgrade() -> None:
    _unforced(TABLE, "DELETE FROM alert_states WHERE kind IN ('proceeds_caution_risk')")
    _shrink(TABLE, "kind", *ADDED_KINDS)
