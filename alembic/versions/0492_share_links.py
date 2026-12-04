"""share links: read-only, expiring links to a shipment for outside people

Revision ID: 0492
Revises: 0499
Create Date: 2026-12-04

Written by hand (ADR 0391).

- New tenant table `share_links` (forced RLS): only the SHA-256 of a link's token is stored, with
  its public `key_id` (unique across workspaces) and the token's last four characters.
- `tenant_for_share_link(text)`: a SECURITY DEFINER function owned by the scheduler role (it
  bypasses RLS), exactly like `tenant_for_api_key` (migration 0075): it returns the tenant id of
  the link with that key id whatever its state (revoked, expired, pending), NULL only for an
  unknown key id. The public page (#222) compares the token's hash inside the tenant's
  transaction and only then looks at the state.

The ticket reserved `down_revision = "0075"`; the branch's head when it was written was 0499, so
it chains there (one head; the orchestrator re-chains at merge).
"""

from __future__ import annotations

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects import postgresql

from app.db.rls import APP_ROLE, SCHEDULER_ROLE, tenant_rls_sql

revision: str = "0492"
down_revision: str | None = "0499"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None

TABLE = "share_links"

KEY_LOOKUP = """
CREATE FUNCTION tenant_for_share_link(p_key_id text)
RETURNS uuid LANGUAGE sql STABLE SECURITY DEFINER
SET search_path = public, pg_temp AS $$
    SELECT tenant_id FROM share_links WHERE key_id = p_key_id LIMIT 1
$$
"""
FUNCTION = ("tenant_for_share_link", "text")


def upgrade() -> None:
    op.create_table(
        TABLE,
        sa.Column("key_id", sa.String(length=32), nullable=False),
        sa.Column("secret_hash", sa.CHAR(length=64), nullable=False),
        sa.Column("token_hint", sa.String(length=4), nullable=False),
        sa.Column("subject_type", sa.String(length=16), nullable=False),
        sa.Column("shipment_id", sa.Uuid(), nullable=False),
        sa.Column(
            "document_ids",
            postgresql.ARRAY(sa.Uuid()),
            server_default=sa.text("'{}'"),
            nullable=False,
        ),
        sa.Column("recipient_name", sa.String(length=200), nullable=False),
        sa.Column("recipient_email", sa.String(length=320), nullable=True),
        sa.Column("show_commercial", sa.Boolean(), server_default=sa.text("false"), nullable=False),
        sa.Column("allow_download", sa.Boolean(), server_default=sa.text("false"), nullable=False),
        sa.Column("note", sa.String(length=1000), nullable=True),
        sa.Column("expires_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("approval_id", sa.Uuid(), nullable=True),
        sa.Column("approved", sa.Boolean(), server_default=sa.text("true"), nullable=False),
        sa.Column("revoked_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("revoked_by", sa.Uuid(), nullable=True),
        sa.Column("last_viewed_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("view_count", sa.Integer(), server_default=sa.text("0"), nullable=False),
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
            "subject_type IN ('shipment', 'document_set')",
            name=op.f("ck_share_links_subject_type_valid"),
        ),
        sa.CheckConstraint("view_count >= 0", name=op.f("ck_share_links_view_count_not_negative")),
        sa.ForeignKeyConstraint(
            ["shipment_id"],
            ["shipments.id"],
            name=op.f("fk_share_links_shipment_id_shipments"),
            ondelete="RESTRICT",
        ),
        sa.PrimaryKeyConstraint("id", name=op.f("pk_share_links")),
        sa.UniqueConstraint("key_id", name=op.f("uq_share_links_key_id")),
    )
    op.create_index(op.f("ix_share_links_tenant_id"), TABLE, ["tenant_id"], unique=False)
    op.create_index(
        "ix_share_links_tenant_shipment", TABLE, ["tenant_id", "shipment_id"], unique=False
    )
    for statement in tenant_rls_sql(TABLE):
        op.execute(statement)

    name, args = FUNCTION
    op.execute(KEY_LOOKUP)
    op.execute(f"GRANT SELECT ON {TABLE} TO {SCHEDULER_ROLE}")
    # The scheduler role owns the function (it bypasses RLS) and may create nothing else.
    op.execute(f"GRANT CREATE ON SCHEMA public TO {SCHEDULER_ROLE}")
    op.execute(f"ALTER FUNCTION {name}({args}) OWNER TO {SCHEDULER_ROLE}")
    op.execute(f"REVOKE CREATE ON SCHEMA public FROM {SCHEDULER_ROLE}")
    op.execute(f"REVOKE ALL ON FUNCTION {name}({args}) FROM PUBLIC")
    op.execute(f"GRANT EXECUTE ON FUNCTION {name}({args}) TO {APP_ROLE}")


def downgrade() -> None:
    name, args = FUNCTION
    op.execute(f"DROP FUNCTION IF EXISTS {name}({args})")
    op.execute(f"REVOKE ALL ON {TABLE} FROM {SCHEDULER_ROLE}")
    op.drop_index("ix_share_links_tenant_shipment", table_name=TABLE)
    op.drop_index(op.f("ix_share_links_tenant_id"), table_name=TABLE)
    op.drop_table(TABLE)
