"""port time zones

Revision ID: 0350
Revises: 0304
Create Date: 2026-12-03

Written by hand (ADR 0358). Adds `ports.time_zone` (IANA name, NULL until the reference seed fills it
from the port's coordinates). No data is touched here; `ports` stays a global reference table.

The reserved parent in the ticket was "0075"; the chain on `dev` now ends at 0439, so this revises
that (one head on the branch).
"""

from __future__ import annotations

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

revision: str = "0350"
down_revision: str | None = "0304"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    op.add_column("ports", sa.Column("time_zone", sa.String(length=64), nullable=True))


def downgrade() -> None:
    op.drop_column("ports", "time_zone")
