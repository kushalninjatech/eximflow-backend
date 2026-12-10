"""Per-workspace usage limit overrides (the platform default lives in `platform_settings`)

Revision ID: 0794
Revises: 0748


Revises: 0494
Create Date: 2026-12-10

Written by hand (ticket #717, ADR 0763).

- `workspace_usage_limits`: tenant table, FORCE RLS (`tenant_rls_sql`), one row per workspace and
  limit key (the nine AI meters and `seats`). `limit_value` NULL = unlimited (an explicit override
  of the platform default); no row = inherit the platform default (key `usage_limits`).

Downgrade drops the table.
"""

from __future__ import annotations

from collections.abc import Sequence
from datetime import datetime

import sqlalchemy as sa
from alembic import op

from app.db.rls import tenant_rls_sql

revision: str = "0794"
down_revision: str | None = "0748"


down_revision: str | None = "0494"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None

TABLE = "workspace_usage_limits"
# Frozen copies of `app.core.usage_limits.LIMIT_KEYS` and `LimitMode`.
KEYS = (
    "document_pages_read",
    "messages_analysed",
    "ai_drafts",
    "autonomous_actions",
    "assistant_questions",
    "voice_minutes",
    "ai_managed_records",
    "external_agent_calls",
    "tracked_containers",
    "seats",
)
MODES = ("alert_only", "pause")


def _now(name: str) -> sa.Column[datetime]:
    return sa.Column(
        name, sa.DateTime(timezone=True), server_default=sa.text("now()"), nullable=False
    )


def _ck(name: str, sql: str) -> sa.CheckConstraint:
    return sa.CheckConstraint(sql, name=op.f(f"ck_{TABLE}_{name}"))


def _in(values: tuple[str, ...]) -> str:
    return ", ".join(f"'{v}'" for v in values)


def upgrade() -> None:
    op.create_table(
        TABLE,
        sa.Column("tenant_id", sa.Uuid(), nullable=False),
        sa.Column("key", sa.String(length=40), nullable=False),
        sa.Column("limit_value", sa.Numeric(18, 4), nullable=True),
        sa.Column("mode", sa.String(length=20), nullable=False),
        sa.Column("note", sa.String(length=500), nullable=True),
        sa.Column("updated_by", sa.Uuid(), nullable=True),
        sa.Column("id", sa.Uuid(), nullable=False),
        _now("created_at"),
        _now("updated_at"),
        sa.PrimaryKeyConstraint("id", name=op.f(f"pk_{TABLE}")),
        sa.ForeignKeyConstraint(
            ["tenant_id"],
            ["tenants.id"],
            name=op.f(f"fk_{TABLE}_tenant_id_tenants"),
            ondelete="CASCADE",
        ),
        sa.ForeignKeyConstraint(
            ["updated_by"],
            ["users.id"],
            name=op.f(f"fk_{TABLE}_updated_by_users"),
            ondelete="SET NULL",
        ),
        sa.UniqueConstraint("tenant_id", "key", name=op.f(f"uq_{TABLE}_tenant_id")),
        _ck("key_valid", f"key IN ({_in(KEYS)})"),
        _ck("mode_valid", f"mode IN ({_in(MODES)})"),
        _ck(
            "limit_value_range",
            "limit_value IS NULL OR (limit_value >= 0 AND limit_value <= 1000000)",
        ),
    )
    op.create_index(op.f(f"ix_{TABLE}_tenant_id"), TABLE, ["tenant_id"])
    for stmt in tenant_rls_sql(TABLE):
        op.execute(stmt)


def downgrade() -> None:
    op.drop_index(op.f(f"ix_{TABLE}_tenant_id"), table_name=TABLE)
    op.drop_table(TABLE)
