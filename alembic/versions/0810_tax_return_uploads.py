"""tax return uploads and their export lines (IGST refund pre-check)

Revision ID: 0810
Revises: 0718
Create Date: 2026-12-11

Written by hand (#864).

- `tax_return_uploads` (tenant table, forced RLS, entity-scoped, ADR 0130): one row per tax
  return uploaded (India: GSTR-1), versioned per kind, tax id and period; re-uploading sets
  `superseded_at` on the previous version, which is kept. The legal entity is the one whose
  registration holds the return's tax id (the service sets it; the `set_entity_id` trigger fills
  it only when an insert gives none).
- `tax_return_lines` (tenant table, forced RLS): the return's export lines (Table 6A), cascading
  with their upload.

Reversible: the downgrade drops the lines, then the uploads. No shared table is changed.
"""

from __future__ import annotations

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

from app.db.rls import tenant_rls_sql

revision: str = "0810"
down_revision: str | None = "0718"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None

UPLOADS = "tax_return_uploads"
LINES = "tax_return_lines"
AMOUNT = sa.Numeric(precision=18, scale=4)


def _timestamps() -> list[sa.Column[object]]:
    return [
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
    ]


def _ck(table: str, name: str, expr: str) -> sa.CheckConstraint:
    return sa.CheckConstraint(expr, name=op.f(f"ck_{table}_{name}"))


def upgrade() -> None:
    t = UPLOADS
    op.create_table(
        t,
        sa.Column("pack_code", sa.String(length=8), nullable=False),
        sa.Column("kind_code", sa.String(length=48), nullable=False),
        sa.Column("tax_id", sa.String(length=32), nullable=False),
        sa.Column("period", sa.String(length=7), nullable=False),
        sa.Column("version", sa.Integer(), nullable=False),
        sa.Column("superseded_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("filename", sa.String(length=255), nullable=False),
        sa.Column("sha256", sa.String(length=64), nullable=False),
        sa.Column("line_count", sa.Integer(), nullable=False),
        sa.Column("entity_id", sa.Uuid(), nullable=False),
        sa.Column("id", sa.Uuid(), nullable=False),
        sa.Column("tenant_id", sa.Uuid(), nullable=False),
        *_timestamps(),
        sa.Column("created_by", sa.Uuid(), nullable=True),
        sa.Column("updated_by", sa.Uuid(), nullable=True),
        _ck(t, "kind_code_format", "kind_code ~ '^[A-Z][A-Z0-9_]{1,47}$'"),
        _ck(t, "period_format", "period ~ '^[0-9]{4}-(0[1-9]|1[0-2])$'"),
        _ck(t, "version_positive", "version >= 1"),
        _ck(t, "line_count_non_negative", "line_count >= 0"),
        sa.ForeignKeyConstraint(
            ["entity_id"],
            ["legal_entities.id"],
            name=op.f(f"fk_{t}_entity_id_legal_entities"),
            ondelete="RESTRICT",
        ),
        sa.PrimaryKeyConstraint("id", name=op.f(f"pk_{t}")),
    )
    op.create_index(op.f(f"ix_{t}_tenant_id"), t, ["tenant_id"])
    op.create_index(op.f(f"ix_{t}_entity_id"), t, ["entity_id"])
    op.create_index(
        "uq_tax_return_uploads_version",
        t,
        ["tenant_id", "kind_code", "tax_id", "period", "version"],
        unique=True,
    )
    op.create_index(
        "uq_tax_return_uploads_current",
        t,
        ["tenant_id", "kind_code", "tax_id", "period"],
        unique=True,
        postgresql_where=sa.text("superseded_at IS NULL"),
    )
    op.create_index(
        "ix_tax_return_uploads_recent", t, ["tenant_id", sa.text("created_at DESC"), "id"]
    )
    # The caller's chosen entity, else the workspace default, when an insert gives none.
    op.execute(
        f"CREATE TRIGGER trg_{t}_entity BEFORE INSERT ON {t} "
        "FOR EACH ROW EXECUTE FUNCTION set_entity_id()"
    )
    for statement in tenant_rls_sql(t):
        op.execute(statement)

    t = LINES
    op.create_table(
        t,
        sa.Column("upload_id", sa.Uuid(), nullable=False),
        sa.Column("line_no", sa.Integer(), nullable=False),
        sa.Column("tax_paid", sa.Boolean(), nullable=False),
        sa.Column("invoice_number", sa.String(length=64), nullable=False),
        sa.Column("invoice_date", sa.Date(), nullable=True),
        sa.Column("currency", sa.String(length=3), nullable=False),
        sa.Column("invoice_value", AMOUNT, nullable=True),
        sa.Column("taxable_value", AMOUNT, nullable=True),
        sa.Column("tax_amount", AMOUNT, nullable=True),
        sa.Column("cess_amount", AMOUNT, nullable=True),
        sa.Column("port_code", sa.String(length=16), nullable=True),
        sa.Column("declaration_number", sa.String(length=35), nullable=True),
        sa.Column("declaration_date", sa.Date(), nullable=True),
        sa.Column("id", sa.Uuid(), nullable=False),
        sa.Column("tenant_id", sa.Uuid(), nullable=False),
        *_timestamps(),
        _ck(t, "invoice_value_non_negative", "invoice_value >= 0"),
        _ck(t, "taxable_value_non_negative", "taxable_value >= 0"),
        _ck(t, "tax_amount_non_negative", "tax_amount >= 0"),
        _ck(t, "cess_amount_non_negative", "cess_amount >= 0"),
        sa.ForeignKeyConstraint(
            ["upload_id"],
            [f"{UPLOADS}.id"],
            name=op.f(f"fk_{t}_upload_id_{UPLOADS}"),
            ondelete="CASCADE",
        ),
        sa.PrimaryKeyConstraint("id", name=op.f(f"pk_{t}")),
    )
    op.create_index(op.f(f"ix_{t}_tenant_id"), t, ["tenant_id"])
    op.create_index(op.f(f"ix_{t}_upload_id"), t, ["upload_id"])
    op.create_index("uq_tax_return_lines_line_no", t, ["upload_id", "line_no"], unique=True)
    for statement in tenant_rls_sql(t):
        op.execute(statement)


def downgrade() -> None:
    # Dropping a table drops its indexes, constraints, trigger, grants and policy with it.
    op.drop_table(LINES)
    op.drop_table(UPLOADS)
