"""interactions: edit, archive and follow-up task

Revision ID: 0499
Revises: 0301
Create Date: 2026-12-03

Written by hand (ADR 0398, BM-165). Columns on the existing `interactions` table:
`version` (NOT NULL, DEFAULT 1, so every existing row backfills to 1), `archived_at`, and `task_id`
(FK `tasks`, ON DELETE SET NULL: the follow-up task created from `next_step_at`). The index
`(tenant_id, created_by, occurred_at DESC)` serves "my calls this week". RLS already covers the
table; reversible.
"""

from __future__ import annotations

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

revision: str = "0499"
down_revision: str | None = "0301"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    op.add_column(
        "interactions",
        sa.Column("version", sa.Integer(), nullable=False, server_default="1"),
    )
    op.add_column("interactions", sa.Column("archived_at", sa.DateTime(timezone=True)))
    op.add_column(
        "interactions",
        sa.Column("task_id", sa.Uuid(), sa.ForeignKey("tasks.id", ondelete="SET NULL")),
    )
    op.create_index(
        "ix_interactions_author",
        "interactions",
        ["tenant_id", "created_by", sa.text("occurred_at DESC")],
    )


def downgrade() -> None:
    op.drop_index("ix_interactions_author", table_name="interactions")
    op.drop_column("interactions", "task_id")
    op.drop_column("interactions", "archived_at")
    op.drop_column("interactions", "version")
