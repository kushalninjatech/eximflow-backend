"""shipment drive syncs get a version column (If-Match on the keep-in-sync PATCH)

Revision ID: 0899
Revises: 0872
Create Date: 2026-12-11

Ticket #980. Existing rows start at version 1.
"""

from __future__ import annotations

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

revision: str = "0899"
down_revision: str | None = "0872"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    op.add_column(
        "shipment_drive_syncs",
        sa.Column("version", sa.Integer(), nullable=False, server_default="1"),
    )


def downgrade() -> None:
    op.drop_column("shipment_drive_syncs", "version")
