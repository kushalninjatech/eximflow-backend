"""bank account party: the bank party behind a company bank account

Revision ID: 0884
Revises: 0876
Create Date: 2026-12-12

Ticket #883 (export proceeds part 2, ADR 0456 "Bank advice chase (#883)").

One nullable column on `company_bank_accounts`: `bank_party_id` → `parties.id` (`ON DELETE
RESTRICT`: parties are archived, never deleted), with its index. The Collections desk asks that
party for the inward remittance document of a payment received into the account. The table
already has row-level security; existing rows read NULL (no bank party). No FK cycle: `parties`
has no reference to `company_bank_accounts`. The downgrade drops the index, the key and the
column.
"""

from __future__ import annotations

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

revision: str = "0884"
down_revision: str | None = "0876"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None

TABLE = "company_bank_accounts"
FK = "fk_company_bank_accounts_bank_party_id_parties"
INDEX = "ix_company_bank_accounts_bank_party_id"


def upgrade() -> None:
    op.add_column(TABLE, sa.Column("bank_party_id", sa.Uuid(), nullable=True))
    op.create_foreign_key(
        op.f(FK), TABLE, "parties", ["bank_party_id"], ["id"], ondelete="RESTRICT"
    )
    op.create_index(op.f(INDEX), TABLE, ["bank_party_id"])


def downgrade() -> None:
    op.drop_index(op.f(INDEX), table_name=TABLE)
    op.drop_constraint(op.f(FK), TABLE, type_="foreignkey")
    op.drop_column(TABLE, "bank_party_id")
