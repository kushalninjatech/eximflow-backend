"""company bank accounts: refund account status, date checked and note

Revision ID: 0882
Revises: 0881
Create Date: 2026-12-11

Ticket #880. Some authorities pay a refund only into an account registered with them and validated
by their payment system (IN: the ICEGATE incentive account, validated by PFMS). Three plain columns
on `company_bank_accounts`: `refund_account_status` (`none` by default, CHECK against
`RefundAccountStatus`), `refund_account_checked_on` and `refund_account_note`. Existing rows read
`none`. Not identifying fields, so not encrypted. No FK, no data rewrite, row security unchanged;
the downgrade drops the CHECK and the columns.
"""

from __future__ import annotations

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

revision: str = "0882"
down_revision: str | None = "0881"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None

TABLE = "company_bank_accounts"
CHECK = "ck_company_bank_accounts_refund_account_status_valid"
STATUSES = ("none", "registered", "validated", "not_validated")


def upgrade() -> None:
    op.add_column(
        TABLE,
        sa.Column(
            "refund_account_status",
            sa.String(length=16),
            server_default=sa.text("'none'"),
            nullable=False,
        ),
    )
    op.add_column(TABLE, sa.Column("refund_account_checked_on", sa.Date(), nullable=True))
    op.add_column(TABLE, sa.Column("refund_account_note", sa.String(length=500), nullable=True))
    values = ", ".join(f"'{s}'" for s in STATUSES)
    op.create_check_constraint(op.f(CHECK), TABLE, f"refund_account_status IN ({values})")


def downgrade() -> None:
    op.drop_constraint(op.f(CHECK), TABLE, type_="check")
    op.drop_column(TABLE, "refund_account_note")
    op.drop_column(TABLE, "refund_account_checked_on")
    op.drop_column(TABLE, "refund_account_status")
