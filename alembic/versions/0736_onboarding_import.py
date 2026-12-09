"""AI onboarding import: batches, their files, proposals; the `onboarding_import` AI switch

Revision ID: 0736
Revises: 0701
Create Date: 2026-12-09

Written by hand (#663, ADR 0724).

- Tenant tables (forced RLS): `onboarding_imports`, `onboarding_import_files`,
  `onboarding_proposals`.
- AI switch `onboarding_import`: `ai_feature_settings.feature` widens from what the database allows
  *now* (other branches widen it too), as in 0612.

The downgrade drops the tables, deletes the settings rows that use `onboarding_import`, and removes
exactly that value from the CHECK (values other modules added stay).
"""

from __future__ import annotations

import re
from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects import postgresql

from app.db.rls import tenant_rls_sql

revision: str = "0736"
down_revision: str | None = "0701"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None

FEATURE = "onboarding_import"
FEATURE_TABLE, FEATURE_COLUMN = "ai_feature_settings", "feature"
TENANT_TABLES = ("onboarding_imports", "onboarding_import_files", "onboarding_proposals")

# The literals of `app.core.onboarding_constants` (a migration imports nothing from it).
BATCH_STATUSES = ("open", "closed")
SOURCE_KINDS = ("pdf", "image", "spreadsheet", "tally_xml", "unsupported")
FILE_STATUSES = ("queued", "reading", "read", "needs_manual", "failed")
PROPOSAL_KINDS = (
    "party",
    "product",
    "company_registration",
    "company_bank_account",
    "numbering_series",
)
PROPOSAL_STATUSES = ("raw", "proposed", "merged", "created", "linked", "rejected")
PROPOSAL_SOURCES = ("ai", "rules", "tally")


def _in(values: Sequence[str]) -> str:
    return ", ".join(f"'{v}'" for v in values)


def _name(table: str, column: str) -> str:
    return f"ck_{table}_{column}_valid"


def _live_values(table: str, column: str) -> tuple[str, ...]:
    """The values the column's CHECK allows today (whatever migrations ran before)."""
    definition = str(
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
    return tuple(dict.fromkeys(re.findall(r"'([^']+)'", definition)))


def _set(table: str, column: str, values: Sequence[str]) -> None:
    op.execute(f"ALTER TABLE {table} DROP CONSTRAINT IF EXISTS {_name(table, column)}")
    op.execute(
        f"ALTER TABLE {table} ADD CONSTRAINT {_name(table, column)} "
        f"CHECK ({column} IN ({_in(values)}))"
    )


def _unforced(table: str, statement: str) -> None:
    """A statement over every workspace's rows: FORCE RLS hides them even from the owner, so it
    is lifted for this one statement, inside the migration's transaction."""
    op.execute(f"ALTER TABLE {table} NO FORCE ROW LEVEL SECURITY")
    op.execute(statement)
    op.execute(f"ALTER TABLE {table} FORCE ROW LEVEL SECURITY")


def _now(name: str) -> sa.Column[object]:
    return sa.Column(
        name, sa.DateTime(timezone=True), server_default=sa.text("now()"), nullable=False
    )


def _base(table: str) -> list[sa.Column[object] | sa.Constraint]:
    return [
        sa.Column("id", sa.Uuid(), nullable=False),
        sa.Column("tenant_id", sa.Uuid(), nullable=False),
        _now("created_at"),
        _now("updated_at"),
        sa.PrimaryKeyConstraint("id", name=op.f(f"pk_{table}")),
        _fk(table, "tenant_id", "tenants", "CASCADE"),
    ]


def _fk(table: str, column: str, ref: str, ondelete: str) -> sa.ForeignKeyConstraint:
    return sa.ForeignKeyConstraint(
        [column], [f"{ref}.id"], name=op.f(f"fk_{table}_{column}_{ref}"), ondelete=ondelete
    )


def _check(table: str, name: str, sql: str) -> sa.CheckConstraint:
    return sa.CheckConstraint(sql, name=op.f(f"ck_{table}_{name}"))


def _one_of(table: str, column: str, values: Sequence[str]) -> sa.CheckConstraint:
    return _check(table, f"{column}_valid", f"{column} IN ({_in(values)})")


def _jsonb(name: str, default: str) -> sa.Column[object]:
    return sa.Column(
        name,
        postgresql.JSONB(astext_type=sa.Text()),
        server_default=sa.text(f"'{default}'::jsonb"),
        nullable=False,
    )


def _int(name: str, default: int) -> sa.Column[object]:
    return sa.Column(name, sa.Integer(), server_default=str(default), nullable=False)


def _cost() -> sa.Column[object]:
    return sa.Column(
        "cost_usd", sa.Numeric(precision=18, scale=6), server_default="0", nullable=False
    )


def _status(default: str) -> sa.Column[object]:
    return sa.Column(
        "status", sa.String(length=16), server_default=sa.text(f"'{default}'"), nullable=False
    )


def upgrade() -> None:
    current = _live_values(FEATURE_TABLE, FEATURE_COLUMN)
    if FEATURE not in current:
        _set(FEATURE_TABLE, FEATURE_COLUMN, (*current, FEATURE))

    t = "onboarding_imports"
    op.create_table(
        t,
        *_base(t),
        sa.Column("created_by", sa.Uuid(), nullable=True),
        sa.Column("updated_by", sa.Uuid(), nullable=True),
        _int("version", 1),
        sa.Column("name", sa.String(length=200), nullable=True),
        _status("open"),
        sa.Column("home_country", sa.String(length=2), nullable=False),
        sa.Column("budget_usd", sa.Numeric(precision=18, scale=4), nullable=False),
        _cost(),
        _jsonb("summary", "{}"),
        sa.Column("closed_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("last_consolidated_at", sa.DateTime(timezone=True), nullable=True),
        _one_of(t, "status", BATCH_STATUSES),
        _check(t, "budget_usd_non_negative", "budget_usd >= 0"),
        _check(t, "cost_usd_non_negative", "cost_usd >= 0"),
    )
    op.create_index(op.f(f"ix_{t}_tenant_id"), t, ["tenant_id"])
    op.create_index("ix_onboarding_imports_tenant_created", t, ["tenant_id", "created_at"])

    t = "onboarding_import_files"
    op.create_table(
        t,
        *_base(t),
        sa.Column("created_by", sa.Uuid(), nullable=True),
        sa.Column("onboarding_import_id", sa.Uuid(), nullable=False),
        sa.Column("filename", sa.String(length=255), nullable=False),
        sa.Column("mime_type", sa.String(length=100), nullable=False),
        sa.Column("size_bytes", sa.Integer(), nullable=False),
        sa.Column("file_sha256", sa.String(length=64), nullable=False),
        sa.Column("file_key", sa.String(length=400), nullable=False),
        sa.Column("source_kind", sa.String(length=16), nullable=False),
        _status("queued"),
        sa.Column("reason", sa.String(length=48), nullable=True),
        sa.Column("doc_type", sa.String(length=32), nullable=True),
        _jsonb("facts", "{}"),
        sa.Column("page_count", sa.Integer(), nullable=True),
        _int("proposals_count", 0),
        sa.Column("import_id", sa.Uuid(), nullable=True),
        sa.Column(
            "ai_run_ids",
            postgresql.ARRAY(sa.Uuid()),
            server_default=sa.text("'{}'"),
            nullable=False,
        ),
        _cost(),
        _int("attempts", 0),
        sa.Column("read_at", sa.DateTime(timezone=True), nullable=True),
        _one_of(t, "source_kind", SOURCE_KINDS),
        _one_of(t, "status", FILE_STATUSES),
        _check(t, "size_bytes_positive", "size_bytes > 0"),
        _fk(t, "onboarding_import_id", "onboarding_imports", "CASCADE"),
        _fk(t, "import_id", "imports", "SET NULL"),
        sa.UniqueConstraint(
            "onboarding_import_id", "file_sha256", name=op.f(f"uq_{t}_onboarding_import_id")
        ),
    )
    op.create_index(op.f(f"ix_{t}_tenant_id"), t, ["tenant_id"])
    op.create_index(
        "ix_onboarding_import_files_batch_status", t, ["onboarding_import_id", "status"]
    )

    t = "onboarding_proposals"
    op.create_table(
        t,
        *_base(t),
        _int("version", 1),
        sa.Column("updated_by", sa.Uuid(), nullable=True),
        sa.Column("onboarding_import_id", sa.Uuid(), nullable=False),
        sa.Column("file_id", sa.Uuid(), nullable=True),
        sa.Column("kind", sa.String(length=32), nullable=False),
        _status("raw"),
        sa.Column("source", sa.String(length=16), nullable=False),
        # Encrypted (one JSON string) on bank rows (ADR 0067).
        _jsonb("values", "{}"),
        _jsonb("edits", "{}"),
        _jsonb("evidence", "[]"),
        _jsonb("field_confidence", "{}"),
        sa.Column("confidence", sa.Numeric(precision=4, scale=3), nullable=True),
        _jsonb("errors", "[]"),
        _jsonb("warnings", "[]"),
        sa.Column("group_key", sa.String(length=300), nullable=True),
        sa.Column("merged_into_id", sa.Uuid(), nullable=True),
        _int("occurrences", 1),
        sa.Column("duplicate_of_type", sa.String(length=32), nullable=True),
        sa.Column("duplicate_of_id", sa.Uuid(), nullable=True),
        sa.Column("duplicate_reason", sa.String(length=200), nullable=True),
        sa.Column("created_record_type", sa.String(length=32), nullable=True),
        sa.Column("created_record_id", sa.Uuid(), nullable=True),
        sa.Column(
            "edited_fields",
            postgresql.ARRAY(sa.Text()),
            server_default=sa.text("'{}'"),
            nullable=False,
        ),
        sa.Column("decided_by", sa.Uuid(), nullable=True),
        sa.Column("decided_at", sa.DateTime(timezone=True), nullable=True),
        _one_of(t, "kind", PROPOSAL_KINDS),
        _one_of(t, "status", PROPOSAL_STATUSES),
        _one_of(t, "source", PROPOSAL_SOURCES),
        _check(
            t,
            "confidence_range",
            "confidence IS NULL OR (confidence >= 0 AND confidence <= 1)",
        ),
        _check(t, "occurrences_positive", "occurrences >= 1"),
        _fk(t, "onboarding_import_id", "onboarding_imports", "CASCADE"),
        _fk(t, "file_id", "onboarding_import_files", "SET NULL"),
        _fk(t, "merged_into_id", "onboarding_proposals", "SET NULL"),
    )
    op.create_index(op.f(f"ix_{t}_tenant_id"), t, ["tenant_id"])
    op.create_index(
        "ix_onboarding_proposals_batch_status_kind",
        t,
        ["onboarding_import_id", "status", "kind"],
    )
    op.create_index(
        "ix_onboarding_proposals_batch_kind_group",
        t,
        ["onboarding_import_id", "kind", "group_key"],
    )

    for table in TENANT_TABLES:
        for statement in tenant_rls_sql(table):
            op.execute(statement)


def downgrade() -> None:
    # Dropping a table drops its indexes, constraints, grants and policy with it.
    for table in reversed(TENANT_TABLES):
        op.drop_table(table)
    _unforced(FEATURE_TABLE, f"DELETE FROM {FEATURE_TABLE} WHERE {FEATURE_COLUMN} = '{FEATURE}'")
    current = _live_values(FEATURE_TABLE, FEATURE_COLUMN)
    if FEATURE in current:
        _set(FEATURE_TABLE, FEATURE_COLUMN, tuple(v for v in current if v != FEATURE))
