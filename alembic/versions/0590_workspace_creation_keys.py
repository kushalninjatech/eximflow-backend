"""workspace creation from the app: who created a tenant and with which idempotency key

Revision ID: 0590
Revises: 0535
Create Date: 2026-12-07

Written by hand (#28, ADR 0457).

`POST /workspaces` is called by a person who has no tenant yet, so its idempotency can't live in
the tenant-scoped `idempotency_keys` table. It lives on the tenant row instead (a global table, no
RLS change):

- `created_by_user_id`: the person who created the workspace from the app (NULL for tenants made
  by the auth provider's webhook, the seed CLI or tests).
- `creation_key` / `creation_request_hash`: the request's `Idempotency-Key` and the hash of its
  body, so a retry replays and a different body with the same key is refused.
- `uq_tenants_creation_key`: one tenant per (person, key); two parallel requests converge on it.

The downgrade drops the index, then the columns.
"""

from __future__ import annotations

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

revision: str = "0590"
down_revision: str | None = "0535"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None

INDEX = "uq_tenants_creation_key"


def upgrade() -> None:
    op.add_column("tenants", sa.Column("created_by_user_id", sa.Uuid(), nullable=True))
    op.add_column("tenants", sa.Column("creation_key", sa.String(length=200), nullable=True))
    op.add_column(
        "tenants", sa.Column("creation_request_hash", sa.String(length=64), nullable=True)
    )
    op.create_foreign_key(
        op.f("fk_tenants_created_by_user_id_users"),
        "tenants",
        "users",
        ["created_by_user_id"],
        ["id"],
    )
    op.create_index(
        INDEX,
        "tenants",
        ["created_by_user_id", "creation_key"],
        unique=True,
        postgresql_where=sa.text("creation_key IS NOT NULL"),
    )


def downgrade() -> None:
    op.drop_index(INDEX, table_name="tenants")
    op.drop_constraint(op.f("fk_tenants_created_by_user_id_users"), "tenants", type_="foreignkey")
    op.drop_column("tenants", "creation_request_hash")
    op.drop_column("tenants", "creation_key")
    op.drop_column("tenants", "created_by_user_id")
