"""the licences report: report key on exports, saved views and view preferences

Revision ID: 0905
Revises: 0904
Create Date: 2026-12-12

Written by hand (ticket #314, ADR 0394 Licences section; the pattern of migration 0835). The ticket
expected no migration; the report keys and view pages are CHECK-constrained, so exports and saved
views of the new report need these values.

`ck_exports_report_valid` on `exports.report` gains `licences`; the page CHECKs on
`saved_views.page` and `view_preferences.page` gain `report:licences`. Each CHECK is recreated as
the live allowed values plus the new ones. The downgrade deletes the rows on the new values (owner
role, row security switched off for that statement only) and recreates the CHECKs without exactly
those values.
"""

from __future__ import annotations

import re
from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

revision: str = "0905"
down_revision: str | None = "0904"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None

# (table, column, new values, column nullable)
TARGETS: tuple[tuple[str, str, tuple[str, ...], bool], ...] = (
    ("exports", "report", ("licences",), True),
    ("saved_views", "page", ("report:licences",), False),
    ("view_preferences", "page", ("report:licences",), False),
)


def _name(table: str, column: str) -> str:
    return f"ck_{table}_{column}_valid"


def _live(table: str, column: str) -> tuple[str, ...]:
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
    return tuple(dict.fromkeys(re.findall(r"'([^']+)'", str(definition))))


def _set(table: str, column: str, values: Sequence[str], nullable: bool) -> None:
    allowed = ", ".join(f"'{v}'" for v in values)
    expr = f"{column} IN ({allowed})"
    if nullable:
        expr = f"{column} IS NULL OR {expr}"
    op.execute(f"ALTER TABLE {table} DROP CONSTRAINT IF EXISTS {_name(table, column)}")
    op.execute(f"ALTER TABLE {table} ADD CONSTRAINT {_name(table, column)} CHECK ({expr})")


def upgrade() -> None:
    for table, column, added, nullable in TARGETS:
        live = _live(table, column)
        _set(table, column, (*live, *(v for v in added if v not in live)), nullable)


def downgrade() -> None:
    for table, column, added, nullable in TARGETS:
        listed = ", ".join(f"'{v}'" for v in added)
        op.execute(f"ALTER TABLE {table} NO FORCE ROW LEVEL SECURITY")
        op.execute(f"DELETE FROM {table} WHERE {column} IN ({listed})")
        op.execute(f"ALTER TABLE {table} FORCE ROW LEVEL SECURITY")
        _set(table, column, tuple(v for v in _live(table, column) if v not in added), nullable)
