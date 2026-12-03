"""memberships: getting-started checklist dismissal

Revision ID: 0301
Revises: 0300
Create Date: 2026-12-03

Written by hand. `memberships.getting_started_dismissed_at` (timestamptz, nullable): when this
member dismissed their getting-started checklist (ONB-08); NULL = still showing. Per member, never
per workspace. Column only; existing members keep NULL.
"""

from __future__ import annotations

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

revision: str = "0301"
down_revision: str | None = "0300"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    op.add_column(
        "memberships",
        sa.Column("getting_started_dismissed_at", sa.DateTime(timezone=True), nullable=True),
    )


def downgrade() -> None:
    op.drop_column("memberships", "getting_started_dismissed_at")
