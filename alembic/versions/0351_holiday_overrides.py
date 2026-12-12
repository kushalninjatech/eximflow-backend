"""holiday overrides: a workspace adds or removes a holiday per country

Revision ID: 0351
Revises: 0748
Create Date: 2026-12-10

Written by hand (ticket #35). The reserved parent in the ticket was "0075"; the chain on `dev` now
ends at 0700, so this revises that (one head on the branch).

Tenant table with forced RLS. At most one live (not archived) override per workspace, country,
subdivision and day; archiving frees the slot.
"""

from __future__ import annotations

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

from app.db.rls import tenant_rls_sql

revision: str = "0351"
down_revision: str | None = "0748"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None

TABLE = "holiday_overrides"


def upgrade() -> None:
    op.create_table(
        TABLE,
        sa.Column("country", sa.String(length=2), nullable=False),
        sa.Column("subdivision", sa.String(length=6), nullable=True),
        sa.Column("day", sa.Date(), nullable=False),
        sa.Column("kind", sa.String(length=8), nullable=False),
        sa.Column("reason", sa.String(length=300), nullable=False),
        sa.Column("archived_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("id", sa.Uuid(), nullable=False),
        sa.Column("tenant_id", sa.Uuid(), nullable=False),
        sa.Column(
            "created_at",
            sa.DateTime(timezone=True),
            server_default=sa.text("now()"),
            nullable=False,
        ),
        sa.Column(
            "updated_at",
            sa.DateTime(timezone=True),
            server_default=sa.text("now()"),
            nullable=False,
        ),
        sa.Column("created_by", sa.Uuid(), nullable=True),
        sa.Column("updated_by", sa.Uuid(), nullable=True),
        sa.CheckConstraint(
            "kind IN ('add', 'remove')", name=op.f("ck_holiday_overrides_kind_valid")
        ),
        sa.PrimaryKeyConstraint("id", name=op.f("pk_holiday_overrides")),
    )
    op.create_index(op.f("ix_holiday_overrides_tenant_id"), TABLE, ["tenant_id"], unique=False)
    op.execute(
        "CREATE UNIQUE INDEX uq_holiday_overrides_live ON holiday_overrides "
        "(tenant_id, country, COALESCE(subdivision, ''), day) WHERE archived_at IS NULL"
    )
    for statement in tenant_rls_sql(TABLE):
        op.execute(statement)


def downgrade() -> None:
    op.execute("DROP INDEX IF EXISTS uq_holiday_overrides_live")
    op.drop_index(op.f("ix_holiday_overrides_tenant_id"), table_name=TABLE)
    op.drop_table(TABLE)
