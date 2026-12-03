"""import side: shipment pre-alerts, advance filings and customs duty lines

Revision ID: 0354
Revises: 0122
Create Date: 2026-12-03

Written by hand (ADR 0283).

- `shipment_pre_alerts`: the notice that goods are on their way to an import shipment (transport
  document, dates, vessel or flight, documents received).
- `advance_filings`: filings the destination pack requires before a transport event, as records
  with a deadline, a named filer and what they reported; EximFlow never files them. Versioned and
  archivable; one live record per (shipment, code, variant).
- `customs_duty_lines`: one row per levy on a line of an import declaration, in the declaration's
  base currency; removed with its declaration line.

All three are tenant tables under forced RLS. No subject kinds, timers or routes are added here
(the wave-1 tickets own them).
"""

from __future__ import annotations

from collections.abc import Sequence
from typing import Any

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects import postgresql

from app.db.rls import tenant_rls_sql

revision: str = "0354"
# The ticket reserved down_revision 0075, but 0075 already has a child (0461 -> 0122); chaining to
# the head keeps one head (tests/integration/test_migrations.py). See ADR 0283 section 7.
down_revision: str | None = "0122"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None

NEW_TABLES = ("shipment_pre_alerts", "advance_filings", "customs_duty_lines")
MONEY = sa.Numeric(precision=18, scale=4)
# A percentage of the base, like the packs' `ImportLevy.rate` (7.5 = 7.5 %).
LEVY_RATE = sa.Numeric(precision=9, scale=4)
FILERS = ("carrier", "house_filer", "importer", "exporter", "representative")
FILING_STATUSES = ("pending", "filed", "not_required", "late")
FACT_STATUSES = ("verified", "to_verify")
DUTY_SOURCES = ("pack", "entered")


def _listed(values: Sequence[str]) -> str:
    return ", ".join(f"'{v}'" for v in values)


def _tenant_columns(*, archived: bool) -> list[sa.Column[Any]]:
    columns: list[sa.Column[Any]] = [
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
    ]
    if archived:
        columns.append(sa.Column("archived_at", sa.DateTime(timezone=True), nullable=True))
    return columns


def upgrade() -> None:
    # ---------------------------------------------------------------- pre-alerts
    op.create_table(
        "shipment_pre_alerts",
        sa.Column("shipment_id", sa.Uuid(), nullable=False),
        sa.Column("received_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("from_party_id", sa.Uuid(), nullable=True),
        sa.Column("transport_doc_no", sa.String(length=64), nullable=True),
        sa.Column("etd", sa.DateTime(timezone=True), nullable=True),
        sa.Column("eta", sa.DateTime(timezone=True), nullable=True),
        sa.Column("vessel_or_flight", sa.String(length=100), nullable=True),
        sa.Column(
            "documents",
            postgresql.JSONB(astext_type=sa.Text()),
            server_default=sa.text("'[]'::jsonb"),
            nullable=False,
        ),
        sa.Column("notes", sa.Text(), nullable=True),
        *_tenant_columns(archived=True),
        sa.CheckConstraint(
            "jsonb_typeof(documents) = 'array'",
            name=op.f("ck_shipment_pre_alerts_documents_array"),
        ),
        sa.ForeignKeyConstraint(
            ["shipment_id"],
            ["shipments.id"],
            name=op.f("fk_shipment_pre_alerts_shipment_id_shipments"),
            ondelete="RESTRICT",
        ),
        sa.ForeignKeyConstraint(
            ["from_party_id"],
            ["parties.id"],
            name=op.f("fk_shipment_pre_alerts_from_party_id_parties"),
            ondelete="RESTRICT",
        ),
        sa.PrimaryKeyConstraint("id", name=op.f("pk_shipment_pre_alerts")),
    )
    op.create_index(op.f("ix_shipment_pre_alerts_tenant_id"), "shipment_pre_alerts", ["tenant_id"])
    op.create_index(
        op.f("ix_shipment_pre_alerts_from_party_id"), "shipment_pre_alerts", ["from_party_id"]
    )
    op.create_index(
        "ix_shipment_pre_alerts_shipment",
        "shipment_pre_alerts",
        ["tenant_id", "shipment_id", "received_at"],
    )

    # ---------------------------------------------------------------- advance filings
    op.create_table(
        "advance_filings",
        sa.Column("shipment_id", sa.Uuid(), nullable=False),
        sa.Column("pack", sa.String(length=4), nullable=False),
        sa.Column("code", sa.String(length=48), nullable=False),
        sa.Column("name", sa.String(length=200), nullable=False),
        sa.Column("mode", sa.String(length=16), nullable=False),
        sa.Column(
            "variant", sa.String(length=32), server_default=sa.text("'default'"), nullable=False
        ),
        sa.Column("event", sa.String(length=16), nullable=False),
        sa.Column("filer", sa.String(length=24), nullable=True),
        sa.Column("filer_party_id", sa.Uuid(), nullable=True),
        sa.Column("due_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("due_rule", sa.Text(), nullable=False),
        sa.Column("time_zone", sa.String(length=64), nullable=True),
        sa.Column(
            "status", sa.String(length=16), server_default=sa.text("'pending'"), nullable=False
        ),
        sa.Column("reference", sa.String(length=64), nullable=True),
        sa.Column("filed_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("reason", sa.Text(), nullable=True),
        sa.Column("fact_status", sa.String(length=16), nullable=False),
        sa.Column("fact_verify", sa.Text(), nullable=True),
        *_tenant_columns(archived=True),
        sa.Column("version", sa.Integer(), nullable=False),
        sa.CheckConstraint(
            f"filer IS NULL OR filer IN ({_listed(FILERS)})",
            name=op.f("ck_advance_filings_filer_valid"),
        ),
        sa.CheckConstraint(
            f"status IN ({_listed(FILING_STATUSES)})",
            name=op.f("ck_advance_filings_status_valid"),
        ),
        sa.CheckConstraint(
            f"fact_status IN ({_listed(FACT_STATUSES)})",
            name=op.f("ck_advance_filings_fact_status_valid"),
        ),
        sa.ForeignKeyConstraint(
            ["shipment_id"],
            ["shipments.id"],
            name=op.f("fk_advance_filings_shipment_id_shipments"),
            ondelete="RESTRICT",
        ),
        sa.ForeignKeyConstraint(
            ["filer_party_id"],
            ["parties.id"],
            name=op.f("fk_advance_filings_filer_party_id_parties"),
            ondelete="RESTRICT",
        ),
        sa.PrimaryKeyConstraint("id", name=op.f("pk_advance_filings")),
    )
    op.create_index(op.f("ix_advance_filings_tenant_id"), "advance_filings", ["tenant_id"])
    op.create_index(
        op.f("ix_advance_filings_filer_party_id"), "advance_filings", ["filer_party_id"]
    )
    op.create_index(
        "uq_advance_filings_live",
        "advance_filings",
        ["tenant_id", "shipment_id", "code", "variant"],
        unique=True,
        postgresql_where=sa.text("archived_at IS NULL"),
    )
    op.create_index("ix_advance_filings_due", "advance_filings", ["tenant_id", "status", "due_at"])

    # ---------------------------------------------------------------- duty lines
    op.create_table(
        "customs_duty_lines",
        sa.Column("declaration_line_id", sa.Uuid(), nullable=False),
        sa.Column("levy_code", sa.String(length=32), nullable=False),
        sa.Column("levy_name", sa.String(length=120), nullable=False),
        sa.Column("position", sa.SmallInteger(), nullable=False),
        sa.Column("base_amount", MONEY, nullable=False),
        sa.Column("rate", LEVY_RATE, nullable=True),
        sa.Column("amount", MONEY, nullable=False),
        sa.Column("currency", sa.CHAR(length=3), nullable=False),
        sa.Column("recoverable", sa.Boolean(), nullable=True),
        sa.Column("source", sa.String(length=16), nullable=False),
        sa.Column("fact_status", sa.String(length=16), nullable=True),
        *_tenant_columns(archived=False),
        sa.CheckConstraint(
            f"source IN ({_listed(DUTY_SOURCES)})",
            name=op.f("ck_customs_duty_lines_source_valid"),
        ),
        sa.CheckConstraint(
            f"fact_status IS NULL OR fact_status IN ({_listed(FACT_STATUSES)})",
            name=op.f("ck_customs_duty_lines_fact_status_valid"),
        ),
        sa.CheckConstraint(
            "currency ~ '^[A-Z]{3}$'", name=op.f("ck_customs_duty_lines_currency_iso")
        ),
        sa.CheckConstraint("position >= 1", name=op.f("ck_customs_duty_lines_position_positive")),
        sa.CheckConstraint(
            "base_amount >= 0", name=op.f("ck_customs_duty_lines_base_not_negative")
        ),
        sa.CheckConstraint("amount >= 0", name=op.f("ck_customs_duty_lines_amount_not_negative")),
        sa.CheckConstraint(
            "rate IS NULL OR rate >= 0", name=op.f("ck_customs_duty_lines_rate_not_negative")
        ),
        sa.ForeignKeyConstraint(
            ["declaration_line_id"],
            ["customs_declaration_lines.id"],
            # The naming convention's name is over 63 characters; SQLAlchemy shortens it so.
            name="fk_customs_duty_lines_declaration_line_id_customs_decla_0c33",
            ondelete="CASCADE",
        ),
        sa.PrimaryKeyConstraint("id", name=op.f("pk_customs_duty_lines")),
    )
    op.create_index(op.f("ix_customs_duty_lines_tenant_id"), "customs_duty_lines", ["tenant_id"])
    op.create_index(
        "uq_customs_duty_lines_levy",
        "customs_duty_lines",
        ["tenant_id", "declaration_line_id", "levy_code"],
        unique=True,
    )

    for table in NEW_TABLES:
        for stmt in tenant_rls_sql(table):
            op.execute(stmt)


def downgrade() -> None:
    op.drop_index("uq_customs_duty_lines_levy", table_name="customs_duty_lines")
    op.drop_index(op.f("ix_customs_duty_lines_tenant_id"), table_name="customs_duty_lines")
    op.drop_table("customs_duty_lines")

    op.drop_index("ix_advance_filings_due", table_name="advance_filings")
    op.drop_index("uq_advance_filings_live", table_name="advance_filings")
    op.drop_index(op.f("ix_advance_filings_filer_party_id"), table_name="advance_filings")
    op.drop_index(op.f("ix_advance_filings_tenant_id"), table_name="advance_filings")
    op.drop_table("advance_filings")

    op.drop_index("ix_shipment_pre_alerts_shipment", table_name="shipment_pre_alerts")
    op.drop_index(op.f("ix_shipment_pre_alerts_from_party_id"), table_name="shipment_pre_alerts")
    op.drop_index(op.f("ix_shipment_pre_alerts_tenant_id"), table_name="shipment_pre_alerts")
    op.drop_table("shipment_pre_alerts")
