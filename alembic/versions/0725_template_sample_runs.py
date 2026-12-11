"""template from a sample: the runs

Revision ID: 0725
Revises: 0887
Create Date: 2026-12-12

Written by hand (ticket #662, ADR 0712).

- New tenant table (forced RLS): `template_sample_runs`, one row per "template from a sample"
  request that reached the model: the sample document, the drafted template (SET NULL), the values
  the draft could not map (at most 100), the items added by default so the template prints what
  the agreement check needs, and the model, prompt version, the model's confidence, escalation
  and cost (hard rule 5).

Downgrade drops the table.
"""

from __future__ import annotations

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects import postgresql

from app.db.rls import tenant_rls_sql

revision: str = "0725"
down_revision: str | None = "0887"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None

TABLE = "template_sample_runs"
# Frozen copies of the StrEnums in app/models/template_sample.py.
STATUSES = ("drafted", "failed")
SOURCE_MODES = ("vision", "text")


def _in(values: Sequence[str]) -> str:
    return ", ".join(f"'{v}'" for v in values)


def _ck(name: str, sql: str) -> sa.CheckConstraint:
    return sa.CheckConstraint(sql, name=op.f(f"ck_{TABLE}_{name}"))


def upgrade() -> None:
    op.create_table(
        TABLE,
        sa.Column("document_id", sa.Uuid(), nullable=False),
        sa.Column("document_type_code", sa.String(length=32), nullable=False),
        sa.Column("locale", sa.String(length=8), nullable=False),
        sa.Column("status", sa.String(length=16), nullable=False),
        sa.Column("source_mode", sa.String(length=8), nullable=False),
        sa.Column("template_id", sa.Uuid(), nullable=True),
        sa.Column(
            "unmapped",
            postgresql.JSONB(astext_type=sa.Text()),
            server_default=sa.text("'[]'::jsonb"),
            nullable=False,
        ),
        sa.Column(
            "added_items",
            postgresql.JSONB(astext_type=sa.Text()),
            server_default=sa.text("'[]'::jsonb"),
            nullable=False,
        ),
        sa.Column("ai_run_id", sa.Uuid(), nullable=True),
        sa.Column("model", sa.String(length=80), nullable=True),
        sa.Column("prompt_version", sa.String(length=50), nullable=True),
        sa.Column("confidence", sa.Numeric(precision=5, scale=4), nullable=True),
        sa.Column("escalated", sa.Boolean(), server_default=sa.text("false"), nullable=False),
        sa.Column("cost_usd", sa.Numeric(precision=12, scale=6), nullable=True),
        sa.Column("error_code", sa.String(length=40), nullable=True),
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
        _ck("status_valid", f"status IN ({_in(STATUSES)})"),
        _ck("source_mode_valid", f"source_mode IN ({_in(SOURCE_MODES)})"),
        _ck("locale_format", "locale ~ '^[a-z]{2}(-[A-Z]{2})?$'"),
        _ck("unmapped_max", "jsonb_array_length(unmapped) <= 100"),
        _ck("added_items_max", "jsonb_array_length(added_items) <= 200"),
        _ck("cost_non_negative", "cost_usd IS NULL OR cost_usd >= 0"),
        _ck("confidence_range", "confidence IS NULL OR (confidence >= 0 AND confidence <= 1)"),
        sa.ForeignKeyConstraint(
            ["document_id"],
            ["documents.id"],
            name=op.f(f"fk_{TABLE}_document_id_documents"),
            ondelete="RESTRICT",
        ),
        sa.ForeignKeyConstraint(
            ["document_type_code"],
            ["document_types.code"],
            name=op.f(f"fk_{TABLE}_document_type_code_document_types"),
        ),
        sa.ForeignKeyConstraint(
            ["template_id"],
            ["document_templates.id"],
            name=op.f(f"fk_{TABLE}_template_id_document_templates"),
            ondelete="SET NULL",
        ),
        sa.PrimaryKeyConstraint("id", name=op.f(f"pk_{TABLE}")),
    )
    op.create_index(op.f(f"ix_{TABLE}_tenant_id"), TABLE, ["tenant_id"])
    op.create_index(op.f(f"ix_{TABLE}_document_id"), TABLE, ["document_id"])
    op.create_index(op.f(f"ix_{TABLE}_template_id"), TABLE, ["template_id"])
    op.create_index("ix_template_sample_runs_tenant_created", TABLE, ["tenant_id", "created_at"])
    for stmt in tenant_rls_sql(TABLE):
        op.execute(stmt)


def downgrade() -> None:
    op.drop_table(TABLE)
