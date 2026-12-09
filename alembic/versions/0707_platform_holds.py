"""platform holds: EximFlow can put a workspace on hold (ADR 0704)

Revision ID: 0707
Revises: 0701
Create Date: 2026-12-09

Written by hand (ticket #714).

`tenants` gains `platform_hold` (null = no hold; `pending_approval`, `suspended` or `declined`),
`platform_hold_reason` (internal, never shown to members) and `platform_hold_at`, plus a partial
index over the held rows. A separate column, not `tenants.status`: `status = suspended` already
means a workspace claim whose sign-in organisation isn't created yet (ADR 0457).

Downgrade drops the index, the CHECK and the three columns.
"""

from __future__ import annotations

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

revision: str = "0707"
down_revision: str | None = "0701"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None

HOLDS = ("pending_approval", "suspended", "declined")


def upgrade() -> None:
    op.add_column("tenants", sa.Column("platform_hold", sa.String(length=20), nullable=True))
    op.add_column(
        "tenants", sa.Column("platform_hold_reason", sa.String(length=500), nullable=True)
    )
    op.add_column(
        "tenants", sa.Column("platform_hold_at", sa.DateTime(timezone=True), nullable=True)
    )
    values = ", ".join(f"'{v}'" for v in HOLDS)
    op.create_check_constraint(
        op.f("ck_tenants_platform_hold_valid"),
        "tenants",
        f"platform_hold IS NULL OR platform_hold IN ({values})",
    )
    op.create_index(
        "ix_tenants_platform_hold",
        "tenants",
        ["platform_hold"],
        postgresql_where=sa.text("platform_hold IS NOT NULL"),
    )


def downgrade() -> None:
    op.drop_index("ix_tenants_platform_hold", table_name="tenants")
    op.drop_constraint(op.f("ck_tenants_platform_hold_valid"), "tenants", type_="check")
    op.drop_column("tenants", "platform_hold_at")
    op.drop_column("tenants", "platform_hold_reason")
    op.drop_column("tenants", "platform_hold")
