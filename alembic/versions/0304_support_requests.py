"""support requests

Revision ID: 0304
Revises: 0439
Create Date: 2026-12-03

Written by hand. One new tenant table with forced RLS: `support_requests`, a member's message to the
EximFlow team (ST-02 "Report this", SH-05 "Contact support"). Delivery is an outbox item of kind
`support.email`; no outbox change is needed (`outbox.kind` is free text).

The reserved parent in the ticket was "0303"; the chain on `dev` ends at 0439, so this revises
that (one head on the branch; the lead re-chains at merge).
"""

from __future__ import annotations

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

from app.db.rls import tenant_rls_sql

revision: str = "0304"
down_revision: str | None = "0439"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None

TABLE = "support_requests"


def upgrade() -> None:
    op.create_table(
        TABLE,
        sa.Column("reference", sa.String(length=16), nullable=False),
        sa.Column("kind", sa.String(length=16), nullable=False),
        sa.Column("message", sa.Text(), nullable=False),
        sa.Column("error_reference", sa.String(length=100), nullable=True),
        sa.Column("page", sa.String(length=300), nullable=True),
        sa.Column("user_agent", sa.String(length=300), nullable=True),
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
            "kind IN ('error_report', 'question', 'feedback')",
            name=op.f("ck_support_requests_kind_valid"),
        ),
        sa.CheckConstraint(
            "char_length(message) BETWEEN 1 AND 2000",
            name=op.f("ck_support_requests_message_length"),
        ),
        sa.CheckConstraint(
            "error_reference IS NULL OR error_reference ~ '^[A-Za-z0-9._:-]{1,100}$'",
            name=op.f("ck_support_requests_error_reference_format"),
        ),
        sa.PrimaryKeyConstraint("id", name=op.f("pk_support_requests")),
    )
    op.create_index(op.f("ix_support_requests_tenant_id"), TABLE, ["tenant_id"])
    op.create_index("uq_support_requests_reference", TABLE, ["tenant_id", "reference"], unique=True)
    for stmt in tenant_rls_sql(TABLE):
        op.execute(stmt)


def downgrade() -> None:
    op.drop_index("uq_support_requests_reference", table_name=TABLE)
    op.drop_index(op.f("ix_support_requests_tenant_id"), table_name=TABLE)
    op.drop_table(TABLE)
