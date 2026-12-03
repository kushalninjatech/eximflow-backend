"""playbooks: task templates with dates relative to a shipment's anchors

Revision ID: 0491
Revises: 0301
Create Date: 2026-12-03

ADR 0390. `playbooks` (tenant RLS, versioned, archivable; steps as a JSONB array) and the task
source `playbook` added to the live `tasks.source` CHECK. Like every migration that changes a
shared CHECK list it extends the values the database allows today and its downgrade removes only
its own value; the downgrade refuses to run while a task still has that source.
"""

from __future__ import annotations

import re
from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects import postgresql

from app.db.rls import tenant_rls_sql

revision: str = "0491"
down_revision: str | None = "0301"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None

TABLE = "playbooks"
CONSTRAINT = "ck_tasks_source_valid"
ADDED = "playbook"


def _live_values() -> tuple[str, ...]:
    """The values `tasks.source` allows today (whatever migrations ran before this one)."""
    definition = (
        op.get_bind()
        .execute(
            sa.text(
                "SELECT pg_get_constraintdef(oid) FROM pg_constraint "
                "WHERE conname = :name AND conrelid = CAST('tasks' AS regclass)"
            ),
            {"name": CONSTRAINT},
        )
        .scalar_one()
    )
    return tuple(dict.fromkeys(re.findall(r"'([^']+)'", str(definition))))


def _set_check(values: Sequence[str]) -> None:
    allowed = ", ".join(f"'{v}'" for v in values)
    op.execute(f"ALTER TABLE tasks DROP CONSTRAINT IF EXISTS {CONSTRAINT}")
    op.execute(f"ALTER TABLE tasks ADD CONSTRAINT {CONSTRAINT} CHECK (source IN ({allowed}))")


def upgrade() -> None:
    op.create_table(
        TABLE,
        sa.Column("name", sa.String(length=120), nullable=False),
        sa.Column("description", sa.Text(), nullable=True),
        sa.Column("applies_to", sa.String(length=200), nullable=True),
        sa.Column(
            "steps",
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
        sa.CheckConstraint("length(trim(name)) > 0", name=op.f("ck_playbooks_name_not_blank")),
        sa.PrimaryKeyConstraint("id", name=op.f("pk_playbooks")),
    )
    op.create_index(op.f("ix_playbooks_tenant_id"), TABLE, ["tenant_id"], unique=False)
    op.create_index(
        "ux_playbooks_tenant_name_live",
        TABLE,
        ["tenant_id", sa.literal_column("lower(name)")],
        unique=True,
        postgresql_where=sa.text("archived_at IS NULL"),
    )
    for stmt in tenant_rls_sql(TABLE):
        op.execute(stmt)

    live = _live_values()
    if ADDED not in live:
        _set_check((*live, ADDED))


def downgrade() -> None:
    # `tasks` has FORCE ROW LEVEL SECURITY, which hides every row from the owner when no tenant is
    # set; lift it for the count (the owner is exempt without it) so the check sees all tenants.
    # DDL is transactional, so the table is never left unforced, even when this raises.
    op.execute("ALTER TABLE tasks NO FORCE ROW LEVEL SECURITY")
    in_use = op.get_bind().execute(
        sa.text("SELECT count(*) FROM tasks WHERE source = :source"), {"source": ADDED}
    )
    count = in_use.scalar_one()
    op.execute("ALTER TABLE tasks FORCE ROW LEVEL SECURITY")
    if count:
        raise RuntimeError(
            "Cannot downgrade 0491: tasks created from a playbook exist (tasks.source = 'playbook'). "
            "Change or remove them first."
        )
    _set_check(tuple(v for v in _live_values() if v != ADDED))

    op.drop_index("ux_playbooks_tenant_name_live", table_name=TABLE)
    op.drop_index(op.f("ix_playbooks_tenant_id"), table_name=TABLE)
    op.drop_table(TABLE)
