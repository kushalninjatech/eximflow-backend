"""desk cases: the steps the desk has finished

Revision ID: 0581
Revises: 0499
Create Date: 2026-12-04

Written by hand (ADR 0451, #411). One column on the existing `desk_cases` table: `done_items`
(JSONB, NOT NULL, DEFAULT '[]'), the plan steps a turn's plan no longer contains, newest first,
each with `done_at` and `done_turn_id`. The plan (`open_items`) is recomputed every turn, so a
finished step leaves no other trace. No desk is registered on any environment yet, so there is
nothing to backfill. RLS already covers the table; reversible.
"""

from __future__ import annotations

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects import postgresql

revision: str = "0581"
down_revision: str | None = "0499"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    op.add_column(
        "desk_cases",
        sa.Column(
            "done_items",
            postgresql.JSONB(astext_type=sa.Text()),
            nullable=False,
            server_default=sa.text("'[]'::jsonb"),
        ),
    )


def downgrade() -> None:
    op.drop_column("desk_cases", "done_items")
