"""company registrations: is_primary, one primary per entity, country and type

Revision ID: 0842
Revises: 0835
Create Date: 2026-12-11

Ticket #921. A service bill has no purchase order, so a multi-state entity's Tally purchase
voucher needs a marked primary GSTIN to know which state is ours. `is_primary` is false by default;
a partial unique index allows one live primary per entity, country and registration type. The
column is a plain addition, so no row security or CHECK changes.
"""

from __future__ import annotations

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

revision: str = "0842"
down_revision: str | None = "0835"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    op.add_column(
        "company_registrations",
        sa.Column("is_primary", sa.Boolean(), server_default=sa.text("false"), nullable=False),
    )
    op.create_index(
        "uq_company_registrations_primary",
        "company_registrations",
        ["entity_id", "country", "type_code"],
        unique=True,
        postgresql_where=sa.text("is_primary AND archived_at IS NULL"),
    )


def downgrade() -> None:
    op.drop_index("uq_company_registrations_primary", table_name="company_registrations")
    op.drop_column("company_registrations", "is_primary")
