"""Purser per role: which roles may use Purser (#655)

Revision ID: 0730
Revises: 0700
Create Date: 2026-12-09

Written by hand. Two columns on `ai_workspace_settings`:

- `purser_roles varchar(32)[] NULL`: the fixed roles that may start a Purser conversation or ask.
  NULL means every member (today's behaviour, so no backfill).
- `purser_custom_role_ids uuid[] NOT NULL DEFAULT '{}'`: custom roles switched on; read only while
  `purser_roles` is not NULL.

The downgrade drops both columns.
"""

from __future__ import annotations

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects import postgresql

revision: str = "0730"
down_revision: str | None = "0700"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None

TABLE = "ai_workspace_settings"


def upgrade() -> None:
    op.add_column(TABLE, sa.Column("purser_roles", postgresql.ARRAY(sa.String(32)), nullable=True))
    op.add_column(
        TABLE,
        sa.Column(
            "purser_custom_role_ids",
            postgresql.ARRAY(sa.Uuid()),
            nullable=False,
            server_default=sa.text("'{}'"),
        ),
    )


def downgrade() -> None:
    op.drop_column(TABLE, "purser_custom_role_ids")
    op.drop_column(TABLE, "purser_roles")
