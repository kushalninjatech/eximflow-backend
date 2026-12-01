"""ai toggles: a workspace's own AI feature switches (tenant RLS)

Revision ID: 0043
Revises: 0031
Create Date: 2026-12-01

ADR 0080. `ai_feature_settings` holds one row per AI switch a workspace has set; a switch without
a row inherits the deployment's. The keys are frozen here (a later feature adds its key with its
own migration).
"""

from __future__ import annotations

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

from app.db.rls import tenant_rls_sql

revision: str = "0043"
down_revision: str | None = "0031"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None

KEYS = (
    "all",
    "smart_inbox",
    "document_reading",
    "document_check",
    "document_drafting",
    "follow_ups",
    "freight_quotes",
    "live_tracking",
    "collections",
    "purser",
    "memory",
    "skills",
    "import_mapping",
)


def upgrade() -> None:
    keys = ", ".join(f"'{k}'" for k in KEYS)
    op.create_table(
        "ai_feature_settings",
        sa.Column("feature", sa.String(length=40), nullable=False),
        sa.Column("enabled", sa.Boolean(), nullable=False),
        sa.Column("id", sa.Uuid(), nullable=False),
        sa.Column("tenant_id", sa.Uuid(), nullable=False),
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
        sa.Column("created_by", sa.Uuid(), nullable=True),
        sa.Column("updated_by", sa.Uuid(), nullable=True),
        sa.CheckConstraint(
            f"feature IN ({keys})", name=op.f("ck_ai_feature_settings_feature_valid")
        ),
        sa.PrimaryKeyConstraint("id", name=op.f("pk_ai_feature_settings")),
    )
    op.create_index(
        op.f("ix_ai_feature_settings_tenant_id"), "ai_feature_settings", ["tenant_id"], unique=False
    )
    op.create_index(
        "uq_ai_feature_settings_feature",
        "ai_feature_settings",
        ["tenant_id", "feature"],
        unique=True,
    )
    for statement in tenant_rls_sql("ai_feature_settings"):
        op.execute(statement)


def downgrade() -> None:
    op.drop_table("ai_feature_settings")
