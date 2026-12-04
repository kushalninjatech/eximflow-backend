"""exports, saved views and view preferences accept the LC register report

Revision ID: 0537
Revises: 0520
Create Date: 2026-12-05

Written by hand (ticket #295).

`ck_exports_report_valid` on `exports.report` gains `lc`; the page CHECKs on `saved_views.page`
and `view_preferences.page` gain `report:lc`. Each CHECK is recreated as the live allowed values
plus the new one, so values other modules added stay (the pattern of migration 0300). The
downgrade deletes the rows on the new values (owner role, row security switched off for that
statement only) and recreates the CHECKs without exactly those values.
"""

from __future__ import annotations

import re
from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

revision: str = "0537"
down_revision: str | None = "0520"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None

# (table, column, new value, column nullable)
TARGETS: tuple[tuple[str, str, str, bool], ...] = (
    ("exports", "report", "lc", True),
    ("saved_views", "page", "report:lc", False),
    ("view_preferences", "page", "report:lc", False),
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
    for table, column, value, nullable in TARGETS:
        live = _live(table, column)
        _set(table, column, live if value in live else (*live, value), nullable)


def downgrade() -> None:
    for table, column, value, nullable in TARGETS:
        op.execute(f"ALTER TABLE {table} NO FORCE ROW LEVEL SECURITY")
        op.execute(f"DELETE FROM {table} WHERE {column} = '{value}'")
        op.execute(f"ALTER TABLE {table} FORCE ROW LEVEL SECURITY")
        _set(table, column, tuple(v for v in _live(table, column) if v != value), nullable)
