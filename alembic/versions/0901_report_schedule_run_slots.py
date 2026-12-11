"""report schedule runs: the slot a scheduled run was for, one run per slot

Revision ID: 0901
Revises: 0885
Create Date: 2026-12-12

Ticket #281, ADR 0393 ("Runs").

`report_schedule_runs.scheduled_for` (nullable: a person's "Send now" has no slot) and a partial
unique index on `(schedule_id, scheduled_for) WHERE trigger = 'schedule'`, so a timer delivered
twice for one slot can never write two runs. The table already has row-level security; this adds
a column and an index only, so existing rows read NULL. The downgrade drops the index, then the
column.
"""

from __future__ import annotations

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

revision: str = "0901"
down_revision: str | None = "0885"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None

TABLE = "report_schedule_runs"
INDEX = "ux_report_schedule_runs_slot"


def upgrade() -> None:
    op.add_column(TABLE, sa.Column("scheduled_for", sa.DateTime(timezone=True), nullable=True))
    op.create_index(
        INDEX,
        TABLE,
        ["schedule_id", "scheduled_for"],
        unique=True,
        postgresql_where=sa.text("trigger = 'schedule'"),
    )


def downgrade() -> None:
    op.drop_index(INDEX, table_name=TABLE)
    op.drop_column(TABLE, "scheduled_for")
