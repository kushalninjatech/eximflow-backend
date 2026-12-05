"""the sales analysis report: report keys, and the salesperson on parties and sales orders

Revision ID: 0538
Revises: 0583
Create Date: 2026-12-05

Written by hand (ticket #299, ADR 0394 Sales section).

`ck_exports_report_valid` on `exports.report` gains `sales`; the page CHECKs on `saved_views.page`
and `view_preferences.page` gain `report:sales`. Each CHECK is recreated as the live allowed
values plus the new one, so values other modules added stay (the pattern of migrations 0300 and
0537). The downgrade deletes the rows on the new values (owner role, row security switched off for
that statement only) and recreates the CHECKs without exactly those values.

`parties.salesperson_user_id` (the member who looks after the buyer) and
`sales_orders.salesperson_user_id` (defaulted from the buyer on create, editable on the order)
are new nullable references to `users`. Existing rows stay empty (no backfill): the report shows
them as "Unassigned".
"""

from __future__ import annotations

import re
from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

revision: str = "0538"
down_revision: str | None = "0583"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None

# (table, column, new value, column nullable)
TARGETS: tuple[tuple[str, str, str, bool], ...] = (
    ("exports", "report", "sales", True),
    ("saved_views", "page", "report:sales", False),
    ("view_preferences", "page", "report:sales", False),
)
SALESPERSON_TABLES: tuple[str, ...] = ("parties", "sales_orders")
COLUMN = "salesperson_user_id"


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
    for table in SALESPERSON_TABLES:
        op.add_column(table, sa.Column(COLUMN, sa.Uuid(), nullable=True))
        op.create_foreign_key(
            op.f(f"fk_{table}_{COLUMN}_users"),
            table,
            "users",
            [COLUMN],
            ["id"],
            ondelete="SET NULL",
        )
        op.create_index(op.f(f"ix_{table}_{COLUMN}"), table, [COLUMN])


def downgrade() -> None:
    for table in reversed(SALESPERSON_TABLES):
        op.drop_index(op.f(f"ix_{table}_{COLUMN}"), table_name=table)
        op.drop_constraint(op.f(f"fk_{table}_{COLUMN}_users"), table, type_="foreignkey")
        op.drop_column(table, COLUMN)
    for table, column, value, nullable in TARGETS:
        op.execute(f"ALTER TABLE {table} NO FORCE ROW LEVEL SECURITY")
        op.execute(f"DELETE FROM {table} WHERE {column} = '{value}'")
        op.execute(f"ALTER TABLE {table} FORCE ROW LEVEL SECURITY")
        _set(table, column, tuple(v for v in _live(table, column) if v != value), nullable)
