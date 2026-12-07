"""AG2 wave base: desk, draft and report-question switches, desk automation keys, ai_drafts and
report_question_runs

Revision ID: 0588
Revises: 0535
Create Date: 2026-12-07

Written by hand (#64, ADR 0456).

- AI switch keys `documentation_desk`, `logistics_desk`, `collections_desk`, `sales_desk`,
  `form_drafts`, `report_questions` (`ai_feature_settings.feature`).
- Automation keys for the four desks (`approvals.automation`, `autonomy_policies.automation`).
- `ai_drafts` (tenant, forced RLS): one row per "Draft with AI" offer.
- `report_question_runs` (tenant, forced RLS): one row per question asked of the reports.

The CHECK lists are extended from what the database allows *now* (other modules add values in
parallel migrations), and the downgrade removes only the values added here, deleting the rows that
use them first (as migration 0120).
"""

from __future__ import annotations

import re
from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects import postgresql

from app.db.rls import tenant_rls_sql

revision: str = "0588"
down_revision: str | None = "0535"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None

DESKS = ("documentation_desk", "logistics_desk", "collections_desk", "sales_desk")
FEATURES = (*DESKS, "form_drafts", "report_questions")
# Values this migration adds to CHECK constraints other modules extend too.
ADDED: dict[tuple[str, str], tuple[str, ...]] = {
    ("ai_feature_settings", "feature"): FEATURES,
    ("approvals", "automation"): DESKS,
    ("autonomy_policies", "automation"): DESKS,
}
NEW_TABLES = ("ai_drafts", "report_question_runs")
DRAFT_STATUSES = ("offered", "saved", "discarded")
QUESTION_STATUSES = ("answered", "unsupported", "failed")


def _in(values: Sequence[str]) -> str:
    return ", ".join(f"'{v}'" for v in values)


def _name(table: str, column: str) -> str:
    return f"ck_{table}_{column}_valid"


def _live_values(table: str, column: str) -> tuple[str, ...]:
    """The values the column's CHECK allows today (whatever migrations ran before)."""
    definition = (
        op.get_bind()
        .execute(
            sa.text(
                "SELECT pg_get_constraintdef(oid) FROM pg_constraint "
                "WHERE conname = :name AND conrelid = CAST(:table AS regclass)"
            ),
            {"name": _name(table, column), "table": table},
        )
        .scalar_one()
    )
    return tuple(dict.fromkeys(re.findall(r"'([^']+)'", str(definition))))


def _set(table: str, column: str, values: Sequence[str]) -> None:
    op.execute(f"ALTER TABLE {table} DROP CONSTRAINT IF EXISTS {_name(table, column)}")
    op.execute(
        f"ALTER TABLE {table} ADD CONSTRAINT {_name(table, column)} "
        f"CHECK ({column} IN ({_in(values)}))"
    )


def _unforced(table: str, statement: str) -> None:
    """A statement over every tenant's rows: FORCE RLS hides them even from the owner, so it is
    lifted for this one statement, inside the migration's transaction."""
    op.execute(f"ALTER TABLE {table} NO FORCE ROW LEVEL SECURITY")
    op.execute(statement)
    op.execute(f"ALTER TABLE {table} FORCE ROW LEVEL SECURITY")


def _base_columns() -> list[sa.Column[object]]:
    return [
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
        sa.Column("user_id", sa.Uuid(), nullable=True),
    ]


def upgrade() -> None:
    for (table, column), values in ADDED.items():
        current = _live_values(table, column)
        _set(table, column, (*current, *(v for v in values if v not in current)))

    t = "ai_drafts"
    op.create_table(
        t,
        *_base_columns(),
        sa.Column("kind", sa.String(length=40), nullable=False),
        sa.Column("subject_type", sa.String(length=40), nullable=True),
        sa.Column("subject_id", sa.Uuid(), nullable=True),
        sa.Column("ai_run_id", sa.Uuid(), nullable=True),
        sa.Column("status", sa.String(length=16), server_default="offered", nullable=False),
        sa.Column("fields_offered", sa.Integer(), server_default="0", nullable=False),
        sa.Column("fields_kept", sa.Integer(), nullable=True),
        sa.Column("fields_changed", sa.Integer(), nullable=True),
        sa.Column("decided_at", sa.DateTime(timezone=True), nullable=True),
        sa.CheckConstraint(f"status IN ({_in(DRAFT_STATUSES)})", name=op.f(f"ck_{t}_status_valid")),
        sa.CheckConstraint(
            "(subject_type IS NULL) = (subject_id IS NULL)", name=op.f(f"ck_{t}_subject_pair")
        ),
        sa.CheckConstraint(
            "fields_offered >= 0 AND (fields_kept IS NULL OR fields_kept >= 0) "
            "AND (fields_changed IS NULL OR fields_changed >= 0) "
            "AND COALESCE(fields_kept, 0) + COALESCE(fields_changed, 0) <= fields_offered",
            name=op.f(f"ck_{t}_counts"),
        ),
        sa.CheckConstraint(
            "(status = 'offered') = (decided_at IS NULL)", name=op.f(f"ck_{t}_decided")
        ),
        sa.ForeignKeyConstraint(
            ["user_id"], ["users.id"], name=op.f(f"fk_{t}_user_id_users"), ondelete="SET NULL"
        ),
        sa.PrimaryKeyConstraint("id", name=op.f(f"pk_{t}")),
    )
    op.create_index(op.f(f"ix_{t}_tenant_id"), t, ["tenant_id"])
    op.create_index("ix_ai_drafts_tenant_created", t, ["tenant_id", "created_at"])
    op.create_index("ix_ai_drafts_kind", t, ["tenant_id", "kind", "created_at"])

    t = "report_question_runs"
    op.create_table(
        t,
        *_base_columns(),
        sa.Column("question", sa.Text(), nullable=False),
        sa.Column("report_key", sa.String(length=40), nullable=True),
        sa.Column(
            "query",
            postgresql.JSONB(astext_type=sa.Text()),
            server_default=sa.text("'{}'::jsonb"),
            nullable=False,
        ),
        sa.Column("explanation", sa.Text(), nullable=True),
        sa.Column("confidence", sa.Numeric(precision=5, scale=4), nullable=True),
        sa.Column("ai_run_id", sa.Uuid(), nullable=True),
        sa.Column("status", sa.String(length=16), nullable=False),
        sa.CheckConstraint(
            f"status IN ({_in(QUESTION_STATUSES)})", name=op.f(f"ck_{t}_status_valid")
        ),
        sa.CheckConstraint(
            "char_length(question) BETWEEN 1 AND 500", name=op.f(f"ck_{t}_question_length")
        ),
        sa.CheckConstraint(
            "confidence IS NULL OR (confidence >= 0 AND confidence <= 1)",
            name=op.f(f"ck_{t}_confidence_range"),
        ),
        sa.ForeignKeyConstraint(
            ["user_id"], ["users.id"], name=op.f(f"fk_{t}_user_id_users"), ondelete="SET NULL"
        ),
        sa.PrimaryKeyConstraint("id", name=op.f(f"pk_{t}")),
    )
    op.create_index(op.f(f"ix_{t}_tenant_id"), t, ["tenant_id"])
    op.create_index("ix_report_question_runs_tenant_created", t, ["tenant_id", "created_at"])

    for table in NEW_TABLES:
        for statement in tenant_rls_sql(table):
            op.execute(statement)


def downgrade() -> None:
    # Dropping a table drops its indexes, constraints and policy with it.
    for table in reversed(NEW_TABLES):
        op.drop_table(table)
    # Rows only the values added here allow go first; then exactly those values leave the
    # constraints, and values other modules added stay.
    _unforced(
        "ai_feature_settings",
        f"DELETE FROM ai_feature_settings WHERE feature IN ({_in(FEATURES)})",
    )
    # Approvals first: `approvals.autonomy_policy_id` is a RESTRICT key into autonomy_policies.
    _unforced("approvals", f"DELETE FROM approvals WHERE automation IN ({_in(DESKS)})")
    _unforced(
        "autonomy_policies", f"DELETE FROM autonomy_policies WHERE automation IN ({_in(DESKS)})"
    )
    for (table, column), values in ADDED.items():
        _set(table, column, tuple(v for v in _live_values(table, column) if v not in values))
