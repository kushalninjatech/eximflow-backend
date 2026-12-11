"""money at risk AI: rank, sentence and run on `money_at_risk_items`

Revision ID: 0876
Revises: 0874
Create Date: 2026-12-11

Ticket #671, ADR 0701 ("AI layer (#671)").

Four nullable columns written by the snapshot when the `collections` AI feature ranks the open
items: `ai_rank` (1 = most urgent; CHECK `ai_rank >= 1`), `ai_explanation` (one sentence, at most
240 characters), `ai_run_id` (the `ai_runs` row that produced them) and `ai_ranked_at`.

`ai_runs` is partitioned by `created_at` (its primary key is `(id, created_at)`), so `ai_run_id`
carries no foreign key, as other references to runs. The table already has row-level security;
this adds columns only, so existing rows read NULL (never ranked). The downgrade drops the CHECK
and the columns (the AI fields are derived and are recomputed by the next snapshot).
"""

from __future__ import annotations

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

revision: str = "0876"
down_revision: str | None = "0874"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None

TABLE = "money_at_risk_items"


def upgrade() -> None:
    op.add_column(TABLE, sa.Column("ai_rank", sa.Integer(), nullable=True))
    op.add_column(TABLE, sa.Column("ai_explanation", sa.String(240), nullable=True))
    op.add_column(TABLE, sa.Column("ai_run_id", sa.Uuid(), nullable=True))
    op.add_column(TABLE, sa.Column("ai_ranked_at", sa.DateTime(timezone=True), nullable=True))
    op.create_check_constraint(op.f(f"ck_{TABLE}_ai_rank_positive"), TABLE, "ai_rank >= 1")


def downgrade() -> None:
    op.drop_constraint(op.f(f"ck_{TABLE}_ai_rank_positive"), TABLE, type_="check")
    for column in ("ai_ranked_at", "ai_run_id", "ai_explanation", "ai_rank"):
        op.drop_column(TABLE, column)
