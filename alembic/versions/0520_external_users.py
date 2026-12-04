"""external users: outside people with record-level access (portal foundation)

Revision ID: 0520
Revises: 0499
Create Date: 2026-12-04

ADR 0410. Two new tenant tables, both under forced row-level security:

- `external_users`: a customs broker, forwarder, buyer or supplier contact linked to one party of
  the workspace. Never a member. One live row per (tenant, lower(email)); the Clerk user id
  (`auth_subject`) is unique per tenant once the portal resolver stores it.
- `external_access_grants`: the shipments and purchase orders an outside person in `selected`
  mode may see, replaced as a set and kept when the person is archived.
"""

from __future__ import annotations

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

from app.db.rls import tenant_rls_sql

revision: str = "0520"
down_revision: str | None = "0499"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None

USERS = "external_users"
GRANTS = "external_access_grants"


def _ts(name: str, *, nullable: bool = False, now: bool = False) -> sa.Column[object]:
    return sa.Column(
        name,
        sa.DateTime(timezone=True),
        server_default=sa.text("now()") if now else None,
        nullable=nullable,
    )


def upgrade() -> None:
    op.create_table(
        USERS,
        sa.Column("party_id", sa.Uuid(), nullable=False),
        sa.Column("email", sa.String(length=320), nullable=False),
        sa.Column("name", sa.String(length=200), nullable=False),
        sa.Column("kind", sa.String(length=16), nullable=False),
        sa.Column("language", sa.String(length=35), server_default=sa.text("'en'"), nullable=False),
        sa.Column(
            "status", sa.String(length=16), server_default=sa.text("'invited'"), nullable=False
        ),
        sa.Column("access_mode", sa.String(length=16), nullable=False),
        sa.Column("auth_subject", sa.String(length=255), nullable=True),
        sa.Column("invitation_external_id", sa.String(length=255), nullable=True),
        sa.Column("invited_by", sa.Uuid(), nullable=True),
        _ts("invited_at", now=True),
        _ts("invite_expires_at", nullable=True),
        _ts("last_seen_at", nullable=True),
        sa.Column("id", sa.Uuid(), nullable=False),
        sa.Column("tenant_id", sa.Uuid(), nullable=False),
        _ts("created_at", now=True),
        _ts("updated_at", now=True),
        _ts("archived_at", nullable=True),
        sa.Column("version", sa.Integer(), nullable=False),
        sa.CheckConstraint(
            "kind IN ('cha', 'forwarder', 'buyer', 'supplier')",
            name=op.f("ck_external_users_kind_valid"),
        ),
        sa.CheckConstraint(
            "status IN ('invited', 'active', 'suspended')",
            name=op.f("ck_external_users_status_valid"),
        ),
        sa.CheckConstraint(
            "access_mode IN ('all_for_party', 'selected')",
            name=op.f("ck_external_users_access_mode_valid"),
        ),
        sa.CheckConstraint("length(trim(name)) > 0", name=op.f("ck_external_users_name_not_blank")),
        sa.CheckConstraint(
            "length(trim(email)) > 0", name=op.f("ck_external_users_email_not_blank")
        ),
        sa.ForeignKeyConstraint(
            ["party_id"], ["parties.id"], name=op.f("fk_external_users_party_id_parties")
        ),
        sa.PrimaryKeyConstraint("id", name=op.f("pk_external_users")),
    )
    op.create_index(op.f("ix_external_users_tenant_id"), USERS, ["tenant_id"], unique=False)
    op.create_index(
        "ux_external_users_tenant_email_live",
        USERS,
        ["tenant_id", sa.literal_column("lower(email)")],
        unique=True,
        postgresql_where=sa.text("archived_at IS NULL"),
    )
    op.create_index(
        "ux_external_users_tenant_auth_subject",
        USERS,
        ["tenant_id", "auth_subject"],
        unique=True,
        postgresql_where=sa.text("auth_subject IS NOT NULL"),
    )
    op.create_index("ix_external_users_tenant_party", USERS, ["tenant_id", "party_id"])
    op.create_index("ix_external_users_tenant_created", USERS, ["tenant_id", "created_at", "id"])
    for stmt in tenant_rls_sql(USERS):
        op.execute(stmt)

    op.create_table(
        GRANTS,
        sa.Column("external_user_id", sa.Uuid(), nullable=False),
        sa.Column("subject_type", sa.String(length=32), nullable=False),
        sa.Column("subject_id", sa.Uuid(), nullable=False),
        _ts("created_at", now=True),
        sa.Column("id", sa.Uuid(), nullable=False),
        sa.Column("tenant_id", sa.Uuid(), nullable=False),
        sa.CheckConstraint(
            "subject_type IN ('shipment', 'purchase_order')",
            name=op.f("ck_external_access_grants_subject_type_valid"),
        ),
        sa.ForeignKeyConstraint(
            ["external_user_id"],
            ["external_users.id"],
            name=op.f("fk_external_access_grants_external_user_id_external_users"),
            ondelete="CASCADE",
        ),
        sa.PrimaryKeyConstraint("id", name=op.f("pk_external_access_grants")),
    )
    op.create_index(
        op.f("ix_external_access_grants_tenant_id"), GRANTS, ["tenant_id"], unique=False
    )
    op.create_index(
        "ux_external_access_grants_subject",
        GRANTS,
        ["external_user_id", "subject_type", "subject_id"],
        unique=True,
    )
    # "Who outside can see this shipment / purchase order?" (the portal read tickets ask it).
    op.create_index(
        "ix_external_access_grants_tenant_subject",
        GRANTS,
        ["tenant_id", "subject_type", "subject_id"],
        unique=False,
    )
    for stmt in tenant_rls_sql(GRANTS):
        op.execute(stmt)


def downgrade() -> None:
    op.drop_index("ix_external_access_grants_tenant_subject", table_name=GRANTS)
    op.drop_index("ux_external_access_grants_subject", table_name=GRANTS)
    op.drop_index(op.f("ix_external_access_grants_tenant_id"), table_name=GRANTS)
    op.drop_table(GRANTS)
    op.drop_index("ix_external_users_tenant_created", table_name=USERS)
    op.drop_index("ix_external_users_tenant_party", table_name=USERS)
    op.drop_index("ux_external_users_tenant_auth_subject", table_name=USERS)
    op.drop_index("ux_external_users_tenant_email_live", table_name=USERS)
    op.drop_index(op.f("ix_external_users_tenant_id"), table_name=USERS)
    op.drop_table(USERS)
