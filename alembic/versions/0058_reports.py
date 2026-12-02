"""reports: report exports and saved report views

Revision ID: 0058
Revises: 0071
Create Date: 2026-12-02

ADRs 0109-0111 (Build 3, C7).

- `exports`: `report` (the report's key), `group_by`, `sort`; resource `report` and format `pdf`
  join the allowed values; a report export names its report (CHECK).
- `saved_views.page`, `view_preferences.page`: the report pages `report:<key>`.

CHECK value lists are extended from what the database allows *now* (other modules add values in
parallel migrations), and the downgrade removes only the values added here (after deleting the
rows that use them).
"""

from __future__ import annotations

import re
from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

revision: str = "0058"
down_revision: str | None = "0071"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None

REPORTS = (
    "order-book",
    "shipment-register",
    "pending-documents",
    "receivables-ageing",
    "realisation-pending",
    "incentives-pending",
    "export-register",
)
PAGES = tuple(f"report:{key}" for key in REPORTS)

# Values this migration adds to CHECK constraints other modules extend too.
ADDED: dict[tuple[str, str], tuple[str, ...]] = {
    ("exports", "resource"): ("report",),
    ("exports", "format"): ("pdf",),
    ("saved_views", "page"): PAGES,
    ("view_preferences", "page"): PAGES,
}


def _name(table: str, column: str) -> str:
    return f"ck_{table}_{column}_valid"


def _live_values(table: str, column: str) -> tuple[str, ...]:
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
    return tuple(dict.fromkeys(re.findall(r"'([^']+)'", str(definition))))


def _set(table: str, column: str, values: Sequence[str], *, nullable: bool = False) -> None:
    allowed = ", ".join(f"'{v}'" for v in values)
    expr = f"{column} IN ({allowed})"
    if nullable:
        expr = f"{column} IS NULL OR {expr}"
    op.execute(f"ALTER TABLE {table} DROP CONSTRAINT IF EXISTS {_name(table, column)}")
    op.execute(f"ALTER TABLE {table} ADD CONSTRAINT {_name(table, column)} CHECK ({expr})")


def _unforced(table: str, statement: str) -> None:
    """A statement over every tenant's rows: FORCE RLS hides them even from the owner, so it is
    lifted for this one statement, inside the migration's transaction."""
    op.execute(f"ALTER TABLE {table} NO FORCE ROW LEVEL SECURITY")
    op.execute(statement)
    op.execute(f"ALTER TABLE {table} FORCE ROW LEVEL SECURITY")


def upgrade() -> None:
    for (table, column), ours in ADDED.items():
        live = _live_values(table, column)
        _set(table, column, (*live, *(v for v in ours if v not in live)))
    op.add_column("exports", sa.Column("report", sa.String(length=40), nullable=True))
    op.add_column("exports", sa.Column("group_by", sa.String(length=32), nullable=True))
    op.add_column("exports", sa.Column("sort", sa.String(length=40), nullable=True))
    _set("exports", "report", REPORTS, nullable=True)
    op.create_check_constraint(
        "ck_exports_report_named", "exports", "(resource = 'report') = (report IS NOT NULL)"
    )


def downgrade() -> None:
    pages = ", ".join(f"'{p}'" for p in PAGES)
    _unforced("saved_views", f"DELETE FROM saved_views WHERE page IN ({pages})")
    _unforced("view_preferences", f"DELETE FROM view_preferences WHERE page IN ({pages})")
    _unforced("exports", "DELETE FROM exports WHERE resource = 'report' OR format = 'pdf'")
    op.drop_constraint("ck_exports_report_named", "exports", type_="check")
    op.execute(f"ALTER TABLE exports DROP CONSTRAINT IF EXISTS {_name('exports', 'report')}")
    op.drop_column("exports", "sort")
    op.drop_column("exports", "group_by")
    op.drop_column("exports", "report")
    for (table, column), ours in ADDED.items():
        _set(table, column, tuple(v for v in _live_values(table, column) if v not in ours))
