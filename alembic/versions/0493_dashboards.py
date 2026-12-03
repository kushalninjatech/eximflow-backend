"""dashboards: saved sets of report widgets, personal or shared with the team

Revision ID: 0493
Revises: 0301
Create Date: 2026-12-03

Written by hand (ADR 0392).

New tenant table `dashboards` (forced RLS): a named set of widgets (stored as a JSONB array,
edited as one unit), `user` scoped to one owner or `team` scoped to the workspace. A partial unique
index allows one live default dashboard per workspace.
"""

from __future__ import annotations

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects import postgresql

from app.db.rls import tenant_rls_sql

revision: str = "0493"
down_revision: str | None = "0301"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    op.create_table(
        "dashboards",
        sa.Column("name", sa.String(length=120), nullable=False),
        sa.Column("description", sa.Text(), nullable=True),
        sa.Column("scope", sa.String(length=8), nullable=False),
        sa.Column("owner_user_id", sa.Uuid(), nullable=True),
        sa.Column("is_default", sa.Boolean(), server_default=sa.text("false"), nullable=False),
        sa.Column(
            "widgets",
            postgresql.JSONB(astext_type=sa.Text()),
            server_default=sa.text("'[]'::jsonb"),
            nullable=False,
        ),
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
        sa.Column("archived_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("version", sa.Integer(), nullable=False),
        sa.CheckConstraint("scope IN ('user', 'team')", name=op.f("ck_dashboards_scope_valid")),
        sa.CheckConstraint("length(trim(name)) > 0", name=op.f("ck_dashboards_name_not_blank")),
        sa.CheckConstraint(
            "(scope = 'user') = (owner_user_id IS NOT NULL)",
            name=op.f("ck_dashboards_user_scope_has_owner"),
        ),
        sa.ForeignKeyConstraint(
            ["owner_user_id"],
            ["users.id"],
            name=op.f("fk_dashboards_owner_user_id_users"),
            ondelete="CASCADE",
        ),
        sa.PrimaryKeyConstraint("id", name=op.f("pk_dashboards")),
    )
    op.create_index(op.f("ix_dashboards_tenant_id"), "dashboards", ["tenant_id"], unique=False)
    op.create_index(
        "ux_dashboards_default",
        "dashboards",
        ["tenant_id"],
        unique=True,
        postgresql_where=sa.text("is_default AND archived_at IS NULL"),
    )
    op.create_index(
        "ix_dashboards_scope_owner",
        "dashboards",
        ["tenant_id", "scope", "owner_user_id"],
        unique=False,
    )
    for stmt in tenant_rls_sql("dashboards"):
        op.execute(stmt)


def downgrade() -> None:
    op.drop_index("ix_dashboards_scope_owner", table_name="dashboards")
    op.drop_index("ux_dashboards_default", table_name="dashboards")
    op.drop_index(op.f("ix_dashboards_tenant_id"), table_name="dashboards")
    op.drop_table("dashboards")
