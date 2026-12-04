"""legalisations: legalisation jobs for shipment documents, their documents and ordered steps

Revision ID: 0442
Revises: 0440
Create Date: 2026-12-05

Written by hand (ADR 0361).

`down_revision` is "0520", not the "0075" the ticket reserved: "0075" was the head when the ticket
was written and the chain has moved on; the lead re-chains branches when merging (ADR 0006).

New tenant tables (forced RLS): `legalisation_jobs` (one shipment, a needed-by date), their
`legalisation_job_documents` (job, document) and the job's ordered `legalisation_steps`. A job's
status is derived from its steps and is not stored. Steps and document links go with their job.
"""

from __future__ import annotations

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

from app.db.rls import tenant_rls_sql

revision: str = "0442"
down_revision: str | None = "0440"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None

NEW_TABLES = ("legalisation_jobs", "legalisation_job_documents", "legalisation_steps")
KINDS = (
    "chamber_of_commerce",
    "ministry_of_foreign_affairs",
    "apostille",
    "embassy",
    "consulate",
    "notary",
    "other",
)
STATUSES = ("pending", "submitted", "done", "rejected")


def _in(column: str, values: Sequence[str]) -> str:
    listed = ", ".join(f"'{v}'" for v in values)
    return f"{column} IN ({listed})"


def upgrade() -> None:
    op.create_table(
        "legalisation_jobs",
        sa.Column("shipment_id", sa.Uuid(), nullable=False),
        sa.Column("destination_country", sa.String(length=2), nullable=False),
        sa.Column("needed_by", sa.Date(), nullable=True),
        sa.Column("note", sa.Text(), nullable=True),
        sa.Column("version", sa.Integer(), nullable=False),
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
        sa.CheckConstraint(
            "destination_country ~ '^[A-Z]{2}$'",
            name=op.f("ck_legalisation_jobs_destination_country_format"),
        ),
        sa.ForeignKeyConstraint(
            ["shipment_id"],
            ["shipments.id"],
            name=op.f("fk_legalisation_jobs_shipment_id_shipments"),
            ondelete="RESTRICT",
        ),
        sa.PrimaryKeyConstraint("id", name=op.f("pk_legalisation_jobs")),
    )
    op.create_index(op.f("ix_legalisation_jobs_tenant_id"), "legalisation_jobs", ["tenant_id"])
    op.create_index(
        "ix_legalisation_jobs_shipment",
        "legalisation_jobs",
        ["tenant_id", "shipment_id", "created_at"],
    )

    op.create_table(
        "legalisation_job_documents",
        sa.Column("job_id", sa.Uuid(), nullable=False),
        sa.Column("document_id", sa.Uuid(), nullable=False),
        sa.Column("tenant_id", sa.Uuid(), nullable=False),
        sa.ForeignKeyConstraint(
            ["job_id"],
            ["legalisation_jobs.id"],
            name=op.f("fk_legalisation_job_documents_job_id_legalisation_jobs"),
            ondelete="CASCADE",
        ),
        sa.ForeignKeyConstraint(
            ["document_id"],
            ["documents.id"],
            name=op.f("fk_legalisation_job_documents_document_id_documents"),
            ondelete="RESTRICT",
        ),
        sa.PrimaryKeyConstraint(
            "job_id", "document_id", name=op.f("pk_legalisation_job_documents")
        ),
    )
    op.create_index(
        op.f("ix_legalisation_job_documents_tenant_id"),
        "legalisation_job_documents",
        ["tenant_id"],
    )
    op.create_index(
        op.f("ix_legalisation_job_documents_document_id"),
        "legalisation_job_documents",
        ["document_id"],
    )

    op.create_table(
        "legalisation_steps",
        sa.Column("job_id", sa.Uuid(), nullable=False),
        sa.Column("position", sa.Integer(), nullable=False),
        sa.Column("kind", sa.String(length=32), nullable=False),
        sa.Column("authority_name", sa.String(length=200), nullable=True),
        sa.Column("status", sa.String(length=10), nullable=False),
        sa.Column("submitted_on", sa.Date(), nullable=True),
        sa.Column("done_on", sa.Date(), nullable=True),
        sa.Column("reference", sa.String(length=80), nullable=True),
        sa.Column("fee_amount", sa.Numeric(precision=18, scale=4), nullable=True),
        sa.Column("fee_currency", sa.String(length=3), nullable=True),
        sa.Column("reason", sa.Text(), nullable=True),
        sa.Column("id", sa.Uuid(), nullable=False),
        sa.Column("tenant_id", sa.Uuid(), nullable=False),
        sa.CheckConstraint(_in("kind", KINDS), name=op.f("ck_legalisation_steps_kind_valid")),
        sa.CheckConstraint(
            _in("status", STATUSES), name=op.f("ck_legalisation_steps_status_valid")
        ),
        sa.CheckConstraint("position >= 1", name=op.f("ck_legalisation_steps_position_positive")),
        sa.CheckConstraint(
            "(fee_amount IS NULL) = (fee_currency IS NULL)",
            name=op.f("ck_legalisation_steps_fee_has_currency"),
        ),
        sa.CheckConstraint(
            "fee_amount IS NULL OR fee_amount >= 0",
            name=op.f("ck_legalisation_steps_fee_not_negative"),
        ),
        sa.CheckConstraint(
            "fee_currency IS NULL OR fee_currency ~ '^[A-Z]{3}$'",
            name=op.f("ck_legalisation_steps_fee_currency_format"),
        ),
        sa.CheckConstraint(
            "status <> 'rejected' OR reason IS NOT NULL",
            name=op.f("ck_legalisation_steps_rejected_has_reason"),
        ),
        sa.ForeignKeyConstraint(
            ["job_id"],
            ["legalisation_jobs.id"],
            name=op.f("fk_legalisation_steps_job_id_legalisation_jobs"),
            ondelete="CASCADE",
        ),
        sa.PrimaryKeyConstraint("id", name=op.f("pk_legalisation_steps")),
        sa.UniqueConstraint("job_id", "position", name="uq_legalisation_steps_job_position"),
    )
    op.create_index(op.f("ix_legalisation_steps_tenant_id"), "legalisation_steps", ["tenant_id"])
    op.create_index(op.f("ix_legalisation_steps_job_id"), "legalisation_steps", ["job_id"])

    for table in NEW_TABLES:
        for stmt in tenant_rls_sql(table):
            op.execute(stmt)


def downgrade() -> None:
    # Forced RLS hides rows even from the owner: lift it for the clean-up of this migration's
    # own timers and tasks, then drop the tables (their policies go with them).
    for table, where in (
        ("timers", "kind = 'legalisation.needed_by'"),
        ("tasks", "dedupe_key LIKE 'legalisation:%'"),
    ):
        op.execute(f"ALTER TABLE {table} NO FORCE ROW LEVEL SECURITY")
        op.execute(f"DELETE FROM {table} WHERE {where}")
        op.execute(f"ALTER TABLE {table} FORCE ROW LEVEL SECURITY")
    op.drop_table("legalisation_steps")
    op.drop_table("legalisation_job_documents")
    op.drop_table("legalisation_jobs")
