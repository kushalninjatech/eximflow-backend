"""realisation requests: extension, write-off and reduction requests for unrealised proceeds

Revision ID: 0464
Revises: 0468
Create Date: 2026-12-03

Written by hand (ADR 0375).

New tenant tables (forced RLS):
- `realisation_requests`: one request to the bank, numbered `RRQ/{fy}/{seq}`, with its decision.
  A transactional header, so it carries `entity_id` (ADR 0130): the service gives its invoices'
  entity; the `set_entity_id` trigger fills a missing one (caller's entity, else the default);
- `realisation_request_invoices`: the invoices it covers in allocation order, each with the
  internal credit note an approved write-off or reduction booked on it (ADR 0102);
- `realisation_request_links`: the realisation records it names (an approved extension moves
  their deadlines).
Nothing in an existing table changes. The downgrade drops the three tables; the credit notes an
approval booked stay on their invoices (they are ordinary notes).
"""

from __future__ import annotations

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects import postgresql

from app.db.rls import tenant_rls_sql

revision: str = "0464"
down_revision: str | None = "0468"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None

NEW_TABLES = ("realisation_requests", "realisation_request_invoices", "realisation_request_links")
MONEY = sa.Numeric(precision=18, scale=4)
KINDS = ("extension", "write_off", "reduction")
STATUSES = ("draft", "sent", "approved", "rejected", "withdrawn")


def _listed(values: Sequence[str]) -> str:
    return ", ".join(f"'{v}'" for v in values)


def upgrade() -> None:
    # ---------------------------------------------------------------- requests
    t = "realisation_requests"
    op.create_table(
        t,
        sa.Column("ref", sa.String(length=32), nullable=False),
        sa.Column("kind", sa.String(length=16), nullable=False),
        sa.Column("status", sa.String(length=16), nullable=False),
        sa.Column("pack_code", sa.String(length=8), nullable=False),
        sa.Column("reason", sa.Text(), nullable=False),
        sa.Column("requested_date", sa.Date(), nullable=True),
        sa.Column("extended_deadline", sa.Date(), nullable=True),
        sa.Column("amount", MONEY, nullable=True),
        sa.Column("currency", sa.String(length=3), nullable=True),
        sa.Column("outstanding", MONEY, server_default=sa.text("0"), nullable=False),
        sa.Column("letter_document_id", sa.Uuid(), nullable=True),
        sa.Column("approval_id", sa.Uuid(), nullable=True),
        sa.Column("bank_reference", sa.String(length=64), nullable=True),
        sa.Column("decided_on", sa.Date(), nullable=True),
        sa.Column("decision_note", sa.String(length=500), nullable=True),
        sa.Column(
            "warnings",
            postgresql.JSONB(astext_type=sa.Text()),
            server_default=sa.text("'[]'::jsonb"),
            nullable=False,
        ),
        sa.Column("entity_id", sa.Uuid(), nullable=False),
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
        sa.CheckConstraint(f"kind IN ({_listed(KINDS)})", name=op.f(f"ck_{t}_kind_valid")),
        sa.CheckConstraint(f"status IN ({_listed(STATUSES)})", name=op.f(f"ck_{t}_status_valid")),
        sa.CheckConstraint(
            "currency IS NULL OR currency ~ '^[A-Z]{3}$'", name=op.f(f"ck_{t}_currency_format")
        ),
        sa.CheckConstraint("amount IS NULL OR amount > 0", name=op.f(f"ck_{t}_amount_positive")),
        sa.CheckConstraint("outstanding >= 0", name=op.f(f"ck_{t}_outstanding_non_negative")),
        sa.CheckConstraint(
            "kind <> 'extension' OR (requested_date IS NOT NULL AND amount IS NULL)",
            name=op.f(f"ck_{t}_extension_has_date"),
        ),
        sa.CheckConstraint(
            "kind = 'extension' OR (amount IS NOT NULL AND requested_date IS NULL)",
            name=op.f(f"ck_{t}_amount_request_has_amount"),
        ),
        sa.CheckConstraint(
            "status NOT IN ('approved', 'rejected') OR decided_on IS NOT NULL",
            name=op.f(f"ck_{t}_decision_has_date"),
        ),
        sa.CheckConstraint(
            "status <> 'approved' OR bank_reference IS NOT NULL",
            name=op.f(f"ck_{t}_approval_has_reference"),
        ),
        sa.CheckConstraint(
            "extended_deadline IS NULL OR (kind = 'extension' AND status = 'approved')",
            name=op.f(f"ck_{t}_extended_deadline_when_approved"),
        ),
        sa.ForeignKeyConstraint(
            ["entity_id"],
            ["legal_entities.id"],
            name=op.f(f"fk_{t}_entity_id_legal_entities"),
            ondelete="RESTRICT",
        ),
        sa.ForeignKeyConstraint(
            ["letter_document_id"],
            ["documents.id"],
            name=op.f(f"fk_{t}_letter_document_id_documents"),
            ondelete="RESTRICT",
        ),
        sa.ForeignKeyConstraint(
            ["approval_id"],
            ["approvals.id"],
            name=op.f(f"fk_{t}_approval_id_approvals"),
            ondelete="SET NULL",
        ),
        sa.PrimaryKeyConstraint("id", name=op.f(f"pk_{t}")),
    )
    op.create_index(op.f(f"ix_{t}_tenant_id"), t, ["tenant_id"])
    op.create_index(op.f(f"ix_{t}_entity_id"), t, ["entity_id"])
    op.create_index(op.f(f"ix_{t}_letter_document_id"), t, ["letter_document_id"])
    op.create_index(op.f(f"ix_{t}_approval_id"), t, ["approval_id"])
    op.create_index("uq_realisation_requests_tenant_ref", t, ["tenant_id", "ref"], unique=True)
    op.create_index("ix_realisation_requests_status", t, ["tenant_id", "status", "kind"])
    op.create_index("ix_realisation_requests_created", t, ["tenant_id", "created_at"])
    # No parent row names the entity (the invoices are children), so a missing one comes from the
    # caller's chosen entity, else the workspace default (ADR 0130 §2).
    op.execute(
        f"CREATE TRIGGER trg_{t}_entity BEFORE INSERT ON {t} "
        "FOR EACH ROW EXECUTE FUNCTION set_entity_id()"
    )

    # ---------------------------------------------------------------- invoices covered
    t = "realisation_request_invoices"
    op.create_table(
        t,
        sa.Column("request_id", sa.Uuid(), nullable=False),
        sa.Column("invoice_id", sa.Uuid(), nullable=False),
        sa.Column("position", sa.Integer(), nullable=False),
        sa.Column("outstanding_at_request", MONEY, nullable=False),
        sa.Column("credit_note_id", sa.Uuid(), nullable=True),
        sa.Column("credited_amount", MONEY, nullable=True),
        sa.Column(
            "created_at",
            sa.DateTime(timezone=True),
            server_default=sa.text("now()"),
            nullable=False,
        ),
        sa.Column("id", sa.Uuid(), nullable=False),
        sa.Column("tenant_id", sa.Uuid(), nullable=False),
        sa.CheckConstraint("position >= 0", name=op.f(f"ck_{t}_position_non_negative")),
        sa.CheckConstraint(
            "outstanding_at_request >= 0", name=op.f(f"ck_{t}_outstanding_non_negative")
        ),
        sa.CheckConstraint(
            "(credit_note_id IS NULL) = (credited_amount IS NULL)",
            name=op.f(f"ck_{t}_note_has_amount"),
        ),
        sa.CheckConstraint(
            "credited_amount IS NULL OR credited_amount > 0",
            name=op.f(f"ck_{t}_credited_amount_positive"),
        ),
        sa.ForeignKeyConstraint(
            ["request_id"],
            ["realisation_requests.id"],
            name=op.f(f"fk_{t}_request_id_realisation_requests"),
            ondelete="CASCADE",
        ),
        sa.ForeignKeyConstraint(
            ["invoice_id"],
            ["invoices.id"],
            name=op.f(f"fk_{t}_invoice_id_invoices"),
            ondelete="RESTRICT",
        ),
        sa.ForeignKeyConstraint(
            ["credit_note_id"],
            ["invoice_notes.id"],
            name=op.f(f"fk_{t}_credit_note_id_invoice_notes"),
            ondelete="RESTRICT",
        ),
        sa.PrimaryKeyConstraint("id", name=op.f(f"pk_{t}")),
    )
    op.create_index(op.f(f"ix_{t}_tenant_id"), t, ["tenant_id"])
    op.create_index(op.f(f"ix_{t}_request_id"), t, ["request_id"])
    op.create_index(op.f(f"ix_{t}_invoice_id"), t, ["invoice_id"])
    op.create_index(op.f(f"ix_{t}_credit_note_id"), t, ["credit_note_id"])
    op.create_index(
        "uq_realisation_request_invoices_request_invoice",
        t,
        ["request_id", "invoice_id"],
        unique=True,
    )

    # ---------------------------------------------------------------- realisation records named
    t = "realisation_request_links"
    op.create_table(
        t,
        sa.Column("request_id", sa.Uuid(), nullable=False),
        sa.Column("realisation_id", sa.Uuid(), nullable=False),
        sa.Column(
            "created_at",
            sa.DateTime(timezone=True),
            server_default=sa.text("now()"),
            nullable=False,
        ),
        sa.Column("id", sa.Uuid(), nullable=False),
        sa.Column("tenant_id", sa.Uuid(), nullable=False),
        sa.ForeignKeyConstraint(
            ["request_id"],
            ["realisation_requests.id"],
            name=op.f(f"fk_{t}_request_id_realisation_requests"),
            ondelete="CASCADE",
        ),
        sa.ForeignKeyConstraint(
            ["realisation_id"],
            ["realisation_records.id"],
            name=op.f(f"fk_{t}_realisation_id_realisation_records"),
            ondelete="RESTRICT",
        ),
        sa.PrimaryKeyConstraint("id", name=op.f(f"pk_{t}")),
    )
    op.create_index(op.f(f"ix_{t}_tenant_id"), t, ["tenant_id"])
    op.create_index(op.f(f"ix_{t}_request_id"), t, ["request_id"])
    op.create_index(op.f(f"ix_{t}_realisation_id"), t, ["realisation_id"])
    op.create_index(
        "uq_realisation_request_links_request_realisation",
        t,
        ["request_id", "realisation_id"],
        unique=True,
    )

    for table in NEW_TABLES:
        for stmt in tenant_rls_sql(table):
            op.execute(stmt)


def downgrade() -> None:
    # Children first; dropping a table drops its indexes and policies.
    for table in reversed(NEW_TABLES):
        op.drop_table(table)
