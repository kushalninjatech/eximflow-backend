"""web push subscriptions

Revision ID: 0560
Revises: 0585
Create Date: 2026-12-06

Written by hand (#98, ADR 0432).

New tenant table (forced RLS):
- `push_subscriptions`: one row per browser or installed web app a member allowed notifications
  in. `endpoint` is unique per workspace; `p256dh` and `auth` hold ciphertext (field encryption,
  ADR 0067). A subscription is turned off (`disabled_at`) when the push service says it is gone
  or after five failures in a row.

Notification channels live in the preferences' JSON and the outbox kind is free text, so no CHECK
constraint needs to change for the new `push` channel and `notification.push` kind.
"""

from __future__ import annotations

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

from app.db.rls import tenant_rls_sql

revision: str = "0560"
down_revision: str | None = "0585"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None

TABLE = "push_subscriptions"


def upgrade() -> None:
    t = TABLE
    op.create_table(
        t,
        sa.Column("user_id", sa.Uuid(), nullable=False),
        sa.Column("endpoint", sa.Text(), nullable=False),
        sa.Column("p256dh", sa.Text(), nullable=False),
        sa.Column("auth", sa.Text(), nullable=False),
        sa.Column("user_agent", sa.String(length=300), nullable=True),
        sa.Column("last_success_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("failure_count", sa.Integer(), nullable=False, server_default="0"),
        sa.Column("disabled_at", sa.DateTime(timezone=True), nullable=True),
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
        sa.ForeignKeyConstraint(
            ["user_id"], ["users.id"], name=op.f(f"fk_{t}_user_id_users"), ondelete="CASCADE"
        ),
        sa.PrimaryKeyConstraint("id", name=op.f(f"pk_{t}")),
        sa.UniqueConstraint("tenant_id", "endpoint", name=op.f("uq_push_subscriptions_endpoint")),
    )
    op.create_index(op.f(f"ix_{t}_tenant_id"), t, ["tenant_id"])
    op.create_index(
        "ix_push_subscriptions_user_active",
        t,
        ["tenant_id", "user_id"],
        postgresql_where=sa.text("disabled_at IS NULL"),
    )
    for stmt in tenant_rls_sql(t):
        op.execute(stmt)


def downgrade() -> None:
    # Dropping the table drops its indexes, constraints and policy with it.
    op.drop_table(TABLE)
