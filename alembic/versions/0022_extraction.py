"""extraction: document reading runs, auto-accept thresholds per field type, AI analysis of
document-check findings

Revision ID: 0022
Revises: 0015
Create Date: 2026-12-01

ADRs 0046-0048. All three tables are tenant data under forced RLS. No thresholds are seeded: until
a workspace calibrates a field type, every extracted value of it needs review (ADR 0031).
"""

from __future__ import annotations

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects import postgresql

from app.db.rls import tenant_rls_sql

revision: str = "0022"
down_revision: str | None = "0015"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None

TABLES = ("extraction_runs", "extraction_thresholds", "discrepancy_ai_reviews")

_STATUS = "'queued', 'running', 'succeeded', 'needs_review', 'deferred', 'failed', 'skipped'"


def _timestamps() -> list[sa.Column[object]]:
    return [
        sa.Column(
            "created_at", sa.DateTime(timezone=True), server_default=sa.func.now(), nullable=False
        ),
        sa.Column(
            "updated_at", sa.DateTime(timezone=True), server_default=sa.func.now(), nullable=False
        ),
    ]


def upgrade() -> None:
    op.create_table(
        "extraction_runs",
        sa.Column("id", sa.Uuid(), nullable=False),
        sa.Column("tenant_id", sa.Uuid(), nullable=False),
        sa.Column("document_id", sa.Uuid(), nullable=False),
        sa.Column("trigger", sa.String(16), nullable=False),
        sa.Column("status", sa.String(16), nullable=False, server_default="queued"),
        sa.Column("document_type_code", sa.String(32)),
        sa.Column("type_method", sa.String(16)),
        sa.Column("type_confidence", sa.Numeric(5, 4)),
        sa.Column("text_mode", sa.String(16)),
        sa.Column("current_step", sa.String(40)),
        sa.Column(
            "state", postgresql.JSONB(), nullable=False, server_default=sa.text("'{}'::jsonb")
        ),
        sa.Column("fields_written", sa.Integer(), nullable=False, server_default="0"),
        sa.Column("auto_accepted", sa.Integer(), nullable=False, server_default="0"),
        sa.Column("needs_review", sa.Integer(), nullable=False, server_default="0"),
        sa.Column("cost_usd", sa.Numeric(18, 8), nullable=False, server_default="0"),
        sa.Column(
            "ai_run_ids",
            postgresql.ARRAY(sa.Uuid()),
            nullable=False,
            server_default=sa.text("'{}'::uuid[]"),
        ),
        sa.Column("attempts", sa.Integer(), nullable=False, server_default="0"),
        sa.Column("reason", sa.String(200)),
        sa.Column("error", sa.String(500)),
        sa.Column("started_at", sa.DateTime(timezone=True)),
        sa.Column("finished_at", sa.DateTime(timezone=True)),
        *_timestamps(),
        sa.Column("created_by", sa.Uuid()),
        sa.Column("updated_by", sa.Uuid()),
        sa.PrimaryKeyConstraint("id", name=op.f("pk_extraction_runs")),
        sa.ForeignKeyConstraint(
            ["document_id"],
            ["documents.id"],
            name=op.f("fk_extraction_runs_document_id_documents"),
            ondelete="CASCADE",
        ),
        sa.CheckConstraint(f"status IN ({_STATUS})", name=op.f("ck_extraction_runs_status_valid")),
        sa.CheckConstraint(
            "trigger IN ('rendered', 'manual')", name=op.f("ck_extraction_runs_trigger_valid")
        ),
        sa.CheckConstraint(
            "type_method IS NULL OR type_method IN ('declared', 'features', 'model')",
            name=op.f("ck_extraction_runs_type_method_valid"),
        ),
        sa.CheckConstraint(
            "text_mode IS NULL OR text_mode IN ('text', 'ocr', 'mixed', 'vision', 'none')",
            name=op.f("ck_extraction_runs_text_mode_valid"),
        ),
        sa.CheckConstraint(
            "type_confidence IS NULL OR (type_confidence >= 0 AND type_confidence <= 1)",
            name=op.f("ck_extraction_runs_type_confidence_range"),
        ),
        sa.CheckConstraint("attempts >= 0", name=op.f("ck_extraction_runs_attempts_positive")),
    )
    op.create_index(
        "ix_extraction_runs_document", "extraction_runs", ["tenant_id", "document_id", "created_at"]
    )
    op.create_index(
        "uq_extraction_runs_active",
        "extraction_runs",
        ["document_id"],
        unique=True,
        postgresql_where=sa.text("status IN ('queued', 'running')"),
    )

    op.create_table(
        "extraction_thresholds",
        sa.Column("id", sa.Uuid(), nullable=False),
        sa.Column("tenant_id", sa.Uuid(), nullable=False),
        sa.Column("field_key", sa.String(80), nullable=False),
        sa.Column("threshold", sa.Numeric(5, 4), nullable=False),
        sa.Column("method", sa.String(16), nullable=False),
        sa.Column("calibrated_precision", sa.Numeric(5, 4)),
        sa.Column("coverage", sa.Numeric(5, 4)),
        sa.Column("support", sa.Integer()),
        sa.Column("calibrated_at", sa.DateTime(timezone=True)),
        sa.Column("note", sa.Text()),
        sa.Column("version", sa.Integer(), nullable=False, server_default="1"),
        *_timestamps(),
        sa.Column("created_by", sa.Uuid()),
        sa.Column("updated_by", sa.Uuid()),
        sa.PrimaryKeyConstraint("id", name=op.f("pk_extraction_thresholds")),
        sa.ForeignKeyConstraint(
            ["field_key"],
            ["canonical_fields.key"],
            name=op.f("fk_extraction_thresholds_field_key_canonical_fields"),
        ),
        sa.UniqueConstraint(
            "tenant_id", "field_key", name=op.f("uq_extraction_thresholds_tenant_id")
        ),
        sa.CheckConstraint(
            "method IN ('manual', 'calibrated')", name=op.f("ck_extraction_thresholds_method_valid")
        ),
        sa.CheckConstraint(
            "threshold >= 0.5 AND threshold <= 1",
            name=op.f("ck_extraction_thresholds_threshold_range"),
        ),
        sa.CheckConstraint(
            "calibrated_precision IS NULL OR "
            "(calibrated_precision >= 0 AND calibrated_precision <= 1)",
            name=op.f("ck_extraction_thresholds_precision_range"),
        ),
        sa.CheckConstraint(
            "coverage IS NULL OR (coverage >= 0 AND coverage <= 1)",
            name=op.f("ck_extraction_thresholds_coverage_range"),
        ),
        sa.CheckConstraint(
            "support IS NULL OR support >= 0",
            name=op.f("ck_extraction_thresholds_support_positive"),
        ),
    )

    op.create_table(
        "discrepancy_ai_reviews",
        sa.Column("id", sa.Uuid(), nullable=False),
        sa.Column("tenant_id", sa.Uuid(), nullable=False),
        sa.Column("discrepancy_id", sa.Uuid(), nullable=False),
        sa.Column("check_run_id", sa.Uuid(), nullable=False),
        sa.Column("fingerprint", sa.String(32), nullable=False),
        sa.Column("kind", sa.String(16), nullable=False),
        sa.Column("equivalent", sa.Boolean(), nullable=False),
        sa.Column("confidence", sa.Numeric(5, 4), nullable=False),
        sa.Column("explanation", sa.Text(), nullable=False),
        sa.Column("model", sa.String(100), nullable=False),
        sa.Column("prompt_version", sa.String(64), nullable=False),
        sa.Column("ai_run_id", sa.Uuid(), nullable=False),
        sa.Column(
            "quotes", postgresql.JSONB(), nullable=False, server_default=sa.text("'[]'::jsonb")
        ),
        *_timestamps(),
        sa.PrimaryKeyConstraint("id", name=op.f("pk_discrepancy_ai_reviews")),
        sa.ForeignKeyConstraint(
            ["discrepancy_id"],
            ["discrepancies.id"],
            name=op.f("fk_discrepancy_ai_reviews_discrepancy_id_discrepancies"),
            ondelete="CASCADE",
        ),
        sa.ForeignKeyConstraint(
            ["check_run_id"],
            ["check_runs.id"],
            name=op.f("fk_discrepancy_ai_reviews_check_run_id_check_runs"),
            ondelete="CASCADE",
        ),
        sa.UniqueConstraint(
            "discrepancy_id",
            "fingerprint",
            name=op.f("uq_discrepancy_ai_reviews_discrepancy_id"),
        ),
        sa.CheckConstraint(
            "kind IN ('name', 'address', 'description')",
            name=op.f("ck_discrepancy_ai_reviews_kind_valid"),
        ),
        sa.CheckConstraint(
            "confidence >= 0 AND confidence <= 1",
            name=op.f("ck_discrepancy_ai_reviews_confidence_range"),
        ),
    )
    op.create_index(
        "ix_discrepancy_ai_reviews_run", "discrepancy_ai_reviews", ["tenant_id", "check_run_id"]
    )

    for table in TABLES:
        op.create_index(op.f(f"ix_{table}_tenant_id"), table, ["tenant_id"], unique=False)
        for stmt in tenant_rls_sql(table):
            op.execute(stmt)


def downgrade() -> None:
    for table in reversed(TABLES):
        op.execute(f"DROP TABLE IF EXISTS {table}")
