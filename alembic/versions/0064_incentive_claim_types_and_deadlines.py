"""Incentive claims carry the programme's claim type and where their deadline came from.

Revision ID: 0064
Revises: 0057
Create Date: 2026-12-02

ADR 0126: a claim names one of its programme's claim types (US drawback: unused merchandise,
direct identification; China: exempt-credit-refund) and its deadline is computed from the pack's
claim window unless a person entered one. `deadline_source` says which (`pack` / `person`); the two
columns are set together. Existing deadlines were all entered by people, so they become `person`.
An index on (tenant, deadline) serves the "due before" filter of the claims list.

`incentive_claims` has FORCE ROW LEVEL SECURITY, so the backfill lifts it for that one statement
inside the migration's transaction (as 0042 and 0053 do). Downgrade drops the new columns only.
"""

from __future__ import annotations

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

revision: str = "0064"
down_revision: str | None = "0057"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None

TABLE = "incentive_claims"


def upgrade() -> None:
    op.add_column(TABLE, sa.Column("claim_type", sa.String(length=32), nullable=True))
    op.add_column(TABLE, sa.Column("deadline_source", sa.String(length=8), nullable=True))
    op.execute(f"ALTER TABLE {TABLE} NO FORCE ROW LEVEL SECURITY")
    op.execute(
        f"UPDATE {TABLE} SET deadline_source = 'person' WHERE claim_deadline IS NOT NULL"
    )
    op.execute(f"ALTER TABLE {TABLE} FORCE ROW LEVEL SECURITY")
    op.create_check_constraint(
        op.f("ck_incentive_claims_claim_type_format"),
        TABLE,
        "claim_type IS NULL OR claim_type ~ '^[A-Z][A-Z0-9_]{1,31}$'",
    )
    op.create_check_constraint(
        op.f("ck_incentive_claims_deadline_source_valid"),
        TABLE,
        "deadline_source IS NULL OR deadline_source IN ('pack', 'person')",
    )
    op.create_check_constraint(
        op.f("ck_incentive_claims_deadline_has_source"),
        TABLE,
        "(claim_deadline IS NULL) = (deadline_source IS NULL)",
    )
    op.create_index(
        "ix_incentive_claims_deadline", TABLE, ["tenant_id", "claim_deadline"], unique=False
    )


def downgrade() -> None:
    op.drop_index("ix_incentive_claims_deadline", table_name=TABLE)
    op.drop_constraint(op.f("ck_incentive_claims_deadline_has_source"), TABLE, type_="check")
    op.drop_constraint(op.f("ck_incentive_claims_deadline_source_valid"), TABLE, type_="check")
    op.drop_constraint(op.f("ck_incentive_claims_claim_type_format"), TABLE, type_="check")
    op.drop_column(TABLE, "deadline_source")
    op.drop_column(TABLE, "claim_type")
