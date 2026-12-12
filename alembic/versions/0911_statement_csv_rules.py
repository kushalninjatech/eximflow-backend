"""statement column rules per company bank account

Revision ID: 0911
Revises: 0904
Create Date: 2026-12-12

Written by hand (ticket #266). `company_bank_accounts.statement_csv_rule` jsonb NULL: how the
account's bank writes its CSV export (columns, date format, decimal separator). No new table,
so no row-level security change. The ticket's reserved id (0463) is stale; the orchestrator
re-chains this one in the train.
"""

from __future__ import annotations

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects import postgresql

revision: str = "0911"
down_revision: str | None = "0904"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    op.add_column(
        "company_bank_accounts",
        sa.Column("statement_csv_rule", postgresql.JSONB(astext_type=sa.Text()), nullable=True),
    )


def downgrade() -> None:
    op.drop_column("company_bank_accounts", "statement_csv_rule")
