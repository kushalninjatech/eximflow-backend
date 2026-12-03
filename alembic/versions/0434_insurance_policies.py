"""insurance policies and credit buyer limits

Revision ID: 0434
Revises: 0302
Create Date: 2026-12-03

ADR 0354. `insurance_policies` (marine open cover, marine single voyage, credit; versioned,
archivable, tenant RLS) and `insurance_buyer_limits` (the credit insurer's limit per buyer; tenant
RLS). A live policy number is unique per workspace; one limit per buyer per policy.
"""

from __future__ import annotations

from collections.abc import Sequence
from typing import Any

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects import postgresql

from app.db.rls import tenant_rls_sql

revision: str = "0434"
down_revision: str | None = "0302"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None

TABLES = ("insurance_policies", "insurance_buyer_limits")
KINDS = ("marine_open", "marine_single", "credit")
LIMIT_STATUSES = ("approved", "pending", "refused", "cancelled")
MONEY = sa.Numeric(precision=18, scale=4)


def _in(values: Sequence[str]) -> str:
    return ", ".join(f"'{v}'" for v in values)


def _timestamps() -> list[sa.Column[Any]]:
    return [
        sa.Column(
            "created_at",
            sa.DateTime(timezone=True),
            server_default=sa.text("now()"),
            nullable=False,
        ),
        sa.Column(
            "updated_at",
            sa.DateTime(timezone=True),
            server_default=sa.text("now()"),
            nullable=False,
        ),
    ]


def upgrade() -> None:
    op.create_table(
        "insurance_policies",
        sa.Column("kind", sa.String(length=16), nullable=False),
        sa.Column("policy_no", sa.String(length=60), nullable=False),
        sa.Column("insurer_party_id", sa.Uuid(), nullable=True),
        sa.Column("insurer_name", sa.String(length=200), nullable=False),
        sa.Column("broker_name", sa.String(length=200), nullable=True),
        sa.Column("currency", sa.String(length=3), nullable=False),
        sa.Column("valid_from", sa.Date(), nullable=False),
        sa.Column("valid_to", sa.Date(), nullable=False),
        sa.Column("marine", postgresql.JSONB(astext_type=sa.Text()), nullable=True),
        sa.Column("credit", postgresql.JSONB(astext_type=sa.Text()), nullable=True),
        sa.Column("notes", sa.Text(), nullable=True),
        sa.Column("id", sa.Uuid(), nullable=False),
        sa.Column("tenant_id", sa.Uuid(), nullable=False),
        *_timestamps(),
        sa.Column("created_by", sa.Uuid(), nullable=True),
        sa.Column("updated_by", sa.Uuid(), nullable=True),
        sa.Column("archived_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("version", sa.Integer(), nullable=False),
        sa.CheckConstraint(
            f"kind IN ({_in(KINDS)})", name=op.f("ck_insurance_policies_kind_valid")
        ),
        sa.CheckConstraint(
            "valid_to >= valid_from", name=op.f("ck_insurance_policies_valid_dates")
        ),
        sa.CheckConstraint(
            "currency ~ '^[A-Z]{3}$'", name=op.f("ck_insurance_policies_currency_format")
        ),
        sa.ForeignKeyConstraint(
            ["insurer_party_id"],
            ["parties.id"],
            name=op.f("fk_insurance_policies_insurer_party_id_parties"),
            ondelete="RESTRICT",
        ),
        sa.PrimaryKeyConstraint("id", name=op.f("pk_insurance_policies")),
    )
    op.create_index(op.f("ix_insurance_policies_tenant_id"), "insurance_policies", ["tenant_id"])
    op.create_index(
        op.f("ix_insurance_policies_insurer_party_id"), "insurance_policies", ["insurer_party_id"]
    )
    op.create_index(
        "uq_insurance_policies_tenant_no_live",
        "insurance_policies",
        ["tenant_id", "policy_no"],
        unique=True,
        postgresql_where=sa.text("archived_at IS NULL"),
    )
    op.create_index(
        "ix_insurance_policies_valid", "insurance_policies", ["tenant_id", "valid_to", "id"]
    )

    op.create_table(
        "insurance_buyer_limits",
        sa.Column("policy_id", sa.Uuid(), nullable=False),
        sa.Column("party_id", sa.Uuid(), nullable=False),
        sa.Column("limit_amount", MONEY, nullable=False),
        sa.Column("limit_currency", sa.String(length=3), nullable=False),
        sa.Column("status", sa.String(length=12), nullable=False),
        sa.Column("valid_to", sa.Date(), nullable=True),
        sa.Column("id", sa.Uuid(), nullable=False),
        sa.Column("tenant_id", sa.Uuid(), nullable=False),
        *_timestamps(),
        sa.CheckConstraint(
            f"status IN ({_in(LIMIT_STATUSES)})",
            name=op.f("ck_insurance_buyer_limits_status_valid"),
        ),
        sa.CheckConstraint(
            "limit_amount >= 0", name=op.f("ck_insurance_buyer_limits_limit_amount_nonneg")
        ),
        sa.CheckConstraint(
            "limit_currency ~ '^[A-Z]{3}$'",
            name=op.f("ck_insurance_buyer_limits_limit_currency_format"),
        ),
        sa.ForeignKeyConstraint(
            ["policy_id"],
            ["insurance_policies.id"],
            name=op.f("fk_insurance_buyer_limits_policy_id_insurance_policies"),
            ondelete="CASCADE",
        ),
        sa.ForeignKeyConstraint(
            ["party_id"],
            ["parties.id"],
            name=op.f("fk_insurance_buyer_limits_party_id_parties"),
            ondelete="RESTRICT",
        ),
        sa.PrimaryKeyConstraint("id", name=op.f("pk_insurance_buyer_limits")),
    )
    op.create_index(
        op.f("ix_insurance_buyer_limits_tenant_id"), "insurance_buyer_limits", ["tenant_id"]
    )
    op.create_index(
        "uq_insurance_buyer_limits_policy_party",
        "insurance_buyer_limits",
        ["policy_id", "party_id"],
        unique=True,
    )
    op.create_index(
        "ix_insurance_buyer_limits_party", "insurance_buyer_limits", ["tenant_id", "party_id"]
    )

    for table in TABLES:
        for stmt in tenant_rls_sql(table):
            op.execute(stmt)


def downgrade() -> None:
    op.drop_index("ix_insurance_buyer_limits_party", table_name="insurance_buyer_limits")
    op.drop_index("uq_insurance_buyer_limits_policy_party", table_name="insurance_buyer_limits")
    op.drop_index(op.f("ix_insurance_buyer_limits_tenant_id"), table_name="insurance_buyer_limits")
    op.drop_table("insurance_buyer_limits")

    op.drop_index("ix_insurance_policies_valid", table_name="insurance_policies")
    op.drop_index("uq_insurance_policies_tenant_no_live", table_name="insurance_policies")
    op.drop_index(op.f("ix_insurance_policies_insurer_party_id"), table_name="insurance_policies")
    op.drop_index(op.f("ix_insurance_policies_tenant_id"), table_name="insurance_policies")
    op.drop_table("insurance_policies")
