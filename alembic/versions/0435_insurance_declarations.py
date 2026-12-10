"""insurance declarations: one shipment declared under a marine policy

Revision ID: 0435
Revises: 0745
Create Date: 2026-12-10

ADR 0354 ("Declarations", #252). `insurance_declarations` (versioned, archivable, tenant RLS,
forced). `down_revision` is "0745" (the live head at merge), not the "0434" the ticket reserved: "0434" was the head when it
was written and the chain has moved on; one head on the branch (ADR 0006).

Entity scope follows the shipment (ADR 0130 §2): the `set_entity_id` trigger takes `entity_id`
from the declaration's shipment. A shipment has at most one live declaration: the partial unique
index covers declarations that are neither cancelled nor archived (the ticket says only "not
cancelled"; an archived draft must not block a new declaration for the shipment).
"""

from __future__ import annotations

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

from app.db.rls import tenant_rls_sql

revision: str = "0435"
down_revision: str | None = "0745"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None

STATUSES = ("draft", "declared", "certified", "cancelled")
INCOTERMS = ("EXW", "FCA", "FAS", "FOB", "CFR", "CIF", "CPT", "CIP", "DAP", "DPU", "DDP")
MONEY = sa.Numeric(precision=18, scale=4)


def _in(column: str, values: Sequence[str]) -> str:
    return f"{column} IN ({', '.join(repr(v) for v in values)})"


def upgrade() -> None:
    op.create_table(
        "insurance_declarations",
        sa.Column("ref", sa.String(length=40), nullable=False),
        sa.Column("policy_id", sa.Uuid(), nullable=False),
        sa.Column("shipment_id", sa.Uuid(), nullable=False),
        sa.Column("buyer_name", sa.String(length=120), nullable=False),
        sa.Column("origin", sa.String(length=120), nullable=False),
        sa.Column("destination", sa.String(length=120), nullable=False),
        sa.Column("mode", sa.String(length=12), nullable=False),
        sa.Column("departure_date", sa.Date(), nullable=False),
        sa.Column("goods_description", sa.Text(), nullable=False),
        sa.Column("incoterm", sa.String(length=3), nullable=False),
        sa.Column("invoice_amount", MONEY, nullable=False),
        sa.Column("invoice_currency", sa.String(length=3), nullable=False),
        sa.Column("freight_amount", MONEY, nullable=True),
        sa.Column("freight_currency", sa.String(length=3), nullable=True),
        sa.Column("cif_amount", MONEY, nullable=False),
        sa.Column("insured_amount", MONEY, nullable=False),
        sa.Column("premium_amount", MONEY, nullable=False),
        sa.Column("currency", sa.String(length=3), nullable=False),
        sa.Column("uplift_pct", sa.Numeric(precision=7, scale=4), nullable=False),
        sa.Column("rate_pct", sa.Numeric(precision=9, scale=6), nullable=False),
        sa.Column("status", sa.String(length=10), nullable=False),
        sa.Column("certificate_no", sa.String(length=60), nullable=True),
        sa.Column("declared_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("declared_by", sa.Uuid(), nullable=True),
        sa.Column("declare_within_days", sa.Integer(), nullable=True),
        sa.Column("cancel_reason", sa.Text(), nullable=True),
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
        sa.CheckConstraint(
            _in("status", STATUSES), name=op.f("ck_insurance_declarations_status_valid")
        ),
        sa.CheckConstraint(
            _in("incoterm", INCOTERMS), name=op.f("ck_insurance_declarations_incoterm_valid")
        ),
        sa.CheckConstraint(
            "currency ~ '^[A-Z]{3}$'", name=op.f("ck_insurance_declarations_currency_format")
        ),
        sa.CheckConstraint(
            "invoice_currency ~ '^[A-Z]{3}$'",
            name=op.f("ck_insurance_declarations_invoice_currency_format"),
        ),
        sa.CheckConstraint(
            "freight_currency IS NULL OR freight_currency ~ '^[A-Z]{3}$'",
            name=op.f("ck_insurance_declarations_freight_currency_format"),
        ),
        sa.CheckConstraint(
            "(freight_amount IS NULL) = (freight_currency IS NULL)",
            name=op.f("ck_insurance_declarations_freight_has_currency"),
        ),
        sa.CheckConstraint(
            "status <> 'certified' OR certificate_no IS NOT NULL",
            name=op.f("ck_insurance_declarations_certified_has_number"),
        ),
        sa.CheckConstraint(
            "status <> 'cancelled' OR cancel_reason IS NOT NULL",
            name=op.f("ck_insurance_declarations_cancelled_has_reason"),
        ),
        sa.CheckConstraint(
            "status NOT IN ('declared', 'certified') OR declared_at IS NOT NULL",
            name=op.f("ck_insurance_declarations_declared_has_stamp"),
        ),
        sa.ForeignKeyConstraint(
            ["policy_id"],
            ["insurance_policies.id"],
            name=op.f("fk_insurance_declarations_policy_id_insurance_policies"),
            ondelete="RESTRICT",
        ),
        sa.ForeignKeyConstraint(
            ["shipment_id"],
            ["shipments.id"],
            name=op.f("fk_insurance_declarations_shipment_id_shipments"),
            ondelete="RESTRICT",
        ),
        sa.ForeignKeyConstraint(
            ["entity_id"],
            ["legal_entities.id"],
            name=op.f("fk_insurance_declarations_entity_id_legal_entities"),
            ondelete="RESTRICT",
        ),
        sa.PrimaryKeyConstraint("id", name=op.f("pk_insurance_declarations")),
    )
    op.create_index(
        op.f("ix_insurance_declarations_tenant_id"), "insurance_declarations", ["tenant_id"]
    )
    op.create_index(
        op.f("ix_insurance_declarations_entity_id"), "insurance_declarations", ["entity_id"]
    )
    op.create_index(
        op.f("ix_insurance_declarations_shipment_id"), "insurance_declarations", ["shipment_id"]
    )
    op.create_index(
        "uq_insurance_declarations_shipment_live",
        "insurance_declarations",
        ["tenant_id", "shipment_id"],
        unique=True,
        postgresql_where=sa.text("status <> 'cancelled' AND archived_at IS NULL"),
    )
    op.create_index(
        "uq_insurance_declarations_tenant_ref",
        "insurance_declarations",
        ["tenant_id", "ref"],
        unique=True,
    )
    op.create_index(
        "ix_insurance_declarations_policy", "insurance_declarations", ["policy_id", "status"]
    )
    op.create_index(
        "ix_insurance_declarations_created",
        "insurance_declarations",
        ["tenant_id", "created_at", "id"],
    )
    # The entity of the shipment (ADR 0130 §2).
    op.execute(
        "CREATE TRIGGER trg_insurance_declarations_entity BEFORE INSERT ON "
        "insurance_declarations FOR EACH ROW EXECUTE FUNCTION "
        "set_entity_id('shipments', 'shipment_id')"
    )
    for stmt in tenant_rls_sql("insurance_declarations"):
        op.execute(stmt)


def downgrade() -> None:
    op.execute("DROP TRIGGER IF EXISTS trg_insurance_declarations_entity ON insurance_declarations")
    op.drop_table("insurance_declarations")
