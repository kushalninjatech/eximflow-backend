"""Per-workspace platform AI override (operators turn all AI, or chosen features, off)

Revision ID: 0708
Revises: 0732
Create Date: 2026-12-10

Written by hand (ticket #716, ADR 0706).

- `ops_workspace_ai_overrides`: global table (no `tenant_id`, no RLS), at most one row per
  workspace (`workspace_id` is the primary key); no row = no override. Tenant sessions read their
  own row by `app.tenant_id`; only `/ops/v1` writes it. The app role may SELECT, INSERT, UPDATE
  and DELETE (an override is cleared by deleting its row).

Downgrade drops the table.
"""

from __future__ import annotations

from collections.abc import Sequence
from datetime import datetime

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects import postgresql

from app.db.rls import APP_ROLE

revision: str = "0708"
down_revision: str | None = "0732"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None

TABLE = "ops_workspace_ai_overrides"


def _now(name: str) -> sa.Column[datetime]:
    return sa.Column(
        name, sa.DateTime(timezone=True), server_default=sa.text("now()"), nullable=False
    )


def upgrade() -> None:
    op.create_table(
        TABLE,
        sa.Column("workspace_id", sa.Uuid(), nullable=False),
        sa.Column("all_off", sa.Boolean(), server_default=sa.text("false"), nullable=False),
        sa.Column(
            "features_off",
            postgresql.ARRAY(sa.String(length=40)),
            server_default=sa.text("'{}'"),
            nullable=False,
        ),
        sa.Column("reason", sa.String(length=500), nullable=False),
        sa.Column("set_by", sa.Uuid(), nullable=True),
        _now("set_at"),
        sa.PrimaryKeyConstraint("workspace_id", name=op.f(f"pk_{TABLE}")),
        sa.ForeignKeyConstraint(
            ["workspace_id"],
            ["tenants.id"],
            name=op.f(f"fk_{TABLE}_workspace_id_tenants"),
            ondelete="CASCADE",
        ),
        sa.ForeignKeyConstraint(
            ["set_by"],
            ["users.id"],
            name=op.f(f"fk_{TABLE}_set_by_users"),
            ondelete="SET NULL",
        ),
        sa.CheckConstraint(
            "all_off OR cardinality(features_off) > 0", name=op.f(f"ck_{TABLE}_something_off")
        ),
    )
    op.execute(f"GRANT SELECT, INSERT, UPDATE, DELETE ON {TABLE} TO {APP_ROLE}")


def downgrade() -> None:
    op.drop_table(TABLE)
