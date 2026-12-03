"""export controls: classifications, licences, drawdowns and end-user statements

Revision ID: 0355
Revises: 0354
Create Date: 2026-12-03

Written by hand (ADR 0284).

New tenant tables (forced RLS):
- `export_control_classifications`: where a product sits on one regime's control list (a code,
  or not listed), the list version, who classified it and how, the evidence document and a
  review date; one live row per product and regime.
- `export_licences`: a legal entity's licences per regime with validity, value and quantity caps,
  what has been drawn, permitted countries, end users and items.
- `export_licence_drawdowns`: what a shipment (line) drew from a licence; reversed, never edited.
- `end_user_statements`: signed statements from a party, stored as documents, per licence.

The API and the checks that write these tables come later (wave 1 of E06).
"""

from __future__ import annotations

from collections.abc import Sequence
from typing import Any

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects import postgresql

from app.db.rls import tenant_rls_sql

revision: str = "0355"
down_revision: str | None = "0354"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None

NEW_TABLES = (
    "export_control_classifications",
    "export_licences",
    "export_licence_drawdowns",
    "end_user_statements",
)
MONEY = sa.Numeric(precision=18, scale=4)
METHODS = ("self", "supplier", "authority", "advisor")
KINDS = ("individual", "global", "general")


def _listed(values: Sequence[str]) -> str:
    return ", ".join(f"'{v}'" for v in values)


def _record_columns(*, versioned: bool) -> list[sa.Column[Any]]:
    """id, tenant, timestamps, audit, archive (and version) columns of a record table."""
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
        sa.Column("archived_at", sa.DateTime(timezone=True), nullable=True),
    ]
    if versioned:
        columns.append(sa.Column("version", sa.Integer(), nullable=False))
    return columns


def upgrade() -> None:
    # ---------------------------------------------------------------- classifications
    t = "export_control_classifications"
    op.create_table(
        t,
        sa.Column("product_id", sa.Uuid(), nullable=False),
        sa.Column("regime", sa.String(length=24), nullable=False),
        sa.Column("code", sa.String(length=32), nullable=True),
        sa.Column("not_listed", sa.Boolean(), nullable=False),
        sa.Column("list_version", sa.String(length=120), nullable=False),
        sa.Column("method", sa.String(length=16), nullable=False),
        sa.Column("classified_by", sa.Uuid(), nullable=False),
        sa.Column("evidence_document_id", sa.Uuid(), nullable=True),
        sa.Column("review_on", sa.Date(), nullable=True),
        sa.Column("notes", sa.Text(), nullable=True),
        *_record_columns(versioned=True),
        sa.CheckConstraint(f"method IN ({_listed(METHODS)})", name=op.f(f"ck_{t}_method_valid")),
        sa.CheckConstraint("not_listed = (code IS NULL)", name=op.f(f"ck_{t}_code_or_not_listed")),
        sa.CheckConstraint("length(trim(regime)) > 0", name=op.f(f"ck_{t}_regime_not_blank")),
        sa.CheckConstraint(
            "code IS NULL OR length(trim(code)) > 0", name=op.f(f"ck_{t}_code_not_blank")
        ),
        sa.CheckConstraint(
            "length(trim(list_version)) > 0", name=op.f(f"ck_{t}_list_version_not_blank")
        ),
        sa.ForeignKeyConstraint(
            ["product_id"],
            ["products.id"],
            name=op.f(f"fk_{t}_product_id_products"),
            ondelete="RESTRICT",
        ),
        sa.ForeignKeyConstraint(
            ["evidence_document_id"],
            ["documents.id"],
            # The naming convention's name, shortened by SQLAlchemy to Postgres's 63 characters.
            name=op.f(f"fk_{t}_evidence_document_id__1a4e"),
            ondelete="RESTRICT",
        ),
        sa.PrimaryKeyConstraint("id", name=op.f(f"pk_{t}")),
    )
    op.create_index(op.f(f"ix_{t}_tenant_id"), t, ["tenant_id"])
    op.create_index(op.f(f"ix_{t}_product_id"), t, ["product_id"])
    op.create_index(op.f(f"ix_{t}_evidence_document_id"), t, ["evidence_document_id"])
    op.create_index(
        f"uq_{t}_live",
        t,
        ["tenant_id", "product_id", "regime"],
        unique=True,
        postgresql_where=sa.text("archived_at IS NULL"),
    )
    op.create_index(f"ix_{t}_regime_code", t, ["tenant_id", "regime", "code"])
    op.create_index(
        f"ix_{t}_review",
        t,
        ["tenant_id", "review_on"],
        postgresql_where=sa.text("review_on IS NOT NULL AND archived_at IS NULL"),
    )

    # ---------------------------------------------------------------- licences
    t = "export_licences"
    op.create_table(
        t,
        sa.Column("entity_id", sa.Uuid(), nullable=False),
        sa.Column("regime", sa.String(length=24), nullable=False),
        sa.Column("authority", sa.String(length=120), nullable=False),
        sa.Column("number", sa.String(length=64), nullable=False),
        sa.Column("kind", sa.String(length=16), nullable=False),
        sa.Column("general_name", sa.String(length=64), nullable=True),
        sa.Column("valid_from", sa.Date(), nullable=True),
        sa.Column("valid_to", sa.Date(), nullable=True),
        sa.Column("currency", sa.CHAR(length=3), nullable=True),
        sa.Column("value_cap", MONEY, nullable=True),
        sa.Column("quantity_cap", MONEY, nullable=True),
        sa.Column("quantity_unit", sa.String(length=8), nullable=True),
        sa.Column("value_used", MONEY, server_default=sa.text("0"), nullable=False),
        sa.Column("quantity_used", MONEY, server_default=sa.text("0"), nullable=False),
        sa.Column(
            "countries",
            postgresql.ARRAY(sa.String(length=2)),
            server_default=sa.text("'{}'"),
            nullable=False,
        ),
        sa.Column(
            "end_users",
            postgresql.JSONB(astext_type=sa.Text()),
            server_default=sa.text("'[]'::jsonb"),
            nullable=False,
        ),
        sa.Column(
            "items",
            postgresql.JSONB(astext_type=sa.Text()),
            server_default=sa.text("'[]'::jsonb"),
            nullable=False,
        ),
        sa.Column("document_id", sa.Uuid(), nullable=True),
        *_record_columns(versioned=True),
        sa.CheckConstraint(f"kind IN ({_listed(KINDS)})", name=op.f(f"ck_{t}_kind_valid")),
        sa.CheckConstraint("length(trim(regime)) > 0", name=op.f(f"ck_{t}_regime_not_blank")),
        sa.CheckConstraint("length(trim(number)) > 0", name=op.f(f"ck_{t}_number_not_blank")),
        sa.CheckConstraint("length(trim(authority)) > 0", name=op.f(f"ck_{t}_authority_not_blank")),
        sa.CheckConstraint(
            "kind <> 'general' OR general_name IS NOT NULL", name=op.f(f"ck_{t}_general_named")
        ),
        sa.CheckConstraint(
            "valid_from IS NULL OR valid_to IS NULL OR valid_to >= valid_from",
            name=op.f(f"ck_{t}_validity_order"),
        ),
        sa.CheckConstraint(
            "currency IS NULL OR currency ~ '^[A-Z]{3}$'", name=op.f(f"ck_{t}_currency_format")
        ),
        sa.CheckConstraint(
            "value_cap IS NULL OR value_cap > 0", name=op.f(f"ck_{t}_value_cap_positive")
        ),
        sa.CheckConstraint(
            "quantity_cap IS NULL OR quantity_cap > 0", name=op.f(f"ck_{t}_quantity_cap_positive")
        ),
        sa.CheckConstraint(
            "currency IS NOT NULL OR (value_cap IS NULL AND value_used = 0)",
            name=op.f(f"ck_{t}_value_has_currency"),
        ),
        sa.CheckConstraint(
            "quantity_unit IS NOT NULL OR (quantity_cap IS NULL AND quantity_used = 0)",
            name=op.f(f"ck_{t}_quantity_has_unit"),
        ),
        sa.CheckConstraint("value_used >= 0", name=op.f(f"ck_{t}_value_used_not_negative")),
        sa.CheckConstraint("quantity_used >= 0", name=op.f(f"ck_{t}_quantity_used_not_negative")),
        sa.CheckConstraint(
            "array_to_string(countries, ',', '*') ~ '^([A-Z]{2}(,[A-Z]{2})*)?$'",
            name=op.f(f"ck_{t}_countries_format"),
        ),
        sa.CheckConstraint(
            "jsonb_typeof(end_users) = 'array'", name=op.f(f"ck_{t}_end_users_array")
        ),
        sa.CheckConstraint("jsonb_typeof(items) = 'array'", name=op.f(f"ck_{t}_items_array")),
        sa.ForeignKeyConstraint(
            ["entity_id"],
            ["legal_entities.id"],
            name=op.f(f"fk_{t}_entity_id_legal_entities"),
            ondelete="RESTRICT",
        ),
        sa.ForeignKeyConstraint(
            ["document_id"],
            ["documents.id"],
            name=op.f(f"fk_{t}_document_id_documents"),
            ondelete="RESTRICT",
        ),
        sa.PrimaryKeyConstraint("id", name=op.f(f"pk_{t}")),
    )
    op.create_index(op.f(f"ix_{t}_tenant_id"), t, ["tenant_id"])
    op.create_index(op.f(f"ix_{t}_entity_id"), t, ["entity_id"])
    op.create_index(op.f(f"ix_{t}_document_id"), t, ["document_id"])
    op.create_index(
        f"uq_{t}_tenant_regime_number", t, ["tenant_id", "regime", "number"], unique=True
    )
    op.create_index(f"ix_{t}_entity", t, ["tenant_id", "entity_id", "regime"])
    op.create_index(
        f"ix_{t}_valid_to",
        t,
        ["tenant_id", "valid_to"],
        postgresql_where=sa.text("valid_to IS NOT NULL AND archived_at IS NULL"),
    )

    # ---------------------------------------------------------------- drawdowns
    t = "export_licence_drawdowns"
    op.create_table(
        t,
        sa.Column("licence_id", sa.Uuid(), nullable=False),
        sa.Column("shipment_id", sa.Uuid(), nullable=False),
        sa.Column("shipment_line_id", sa.Uuid(), nullable=True),
        sa.Column("quantity", MONEY, nullable=True),
        sa.Column("value", MONEY, nullable=True),
        sa.Column("currency", sa.CHAR(length=3), nullable=True),
        sa.Column(
            "created_at",
            sa.DateTime(timezone=True),
            server_default=sa.text("now()"),
            nullable=False,
        ),
        sa.Column("created_by", sa.Uuid(), nullable=True),
        sa.Column("reversed_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("id", sa.Uuid(), nullable=False),
        sa.Column("tenant_id", sa.Uuid(), nullable=False),
        sa.CheckConstraint(
            "quantity IS NOT NULL OR value IS NOT NULL", name=op.f(f"ck_{t}_draws_something")
        ),
        sa.CheckConstraint(
            "quantity IS NULL OR quantity > 0", name=op.f(f"ck_{t}_quantity_positive")
        ),
        sa.CheckConstraint("value IS NULL OR value > 0", name=op.f(f"ck_{t}_value_positive")),
        sa.CheckConstraint(
            "(value IS NULL) = (currency IS NULL)", name=op.f(f"ck_{t}_value_has_currency")
        ),
        sa.CheckConstraint(
            "currency IS NULL OR currency ~ '^[A-Z]{3}$'", name=op.f(f"ck_{t}_currency_format")
        ),
        sa.ForeignKeyConstraint(
            ["licence_id"],
            ["export_licences.id"],
            name=op.f(f"fk_{t}_licence_id_export_licences"),
            ondelete="RESTRICT",
        ),
        sa.ForeignKeyConstraint(
            ["shipment_id"],
            ["shipments.id"],
            name=op.f(f"fk_{t}_shipment_id_shipments"),
            ondelete="RESTRICT",
        ),
        sa.ForeignKeyConstraint(
            ["shipment_line_id"],
            ["shipment_lines.id"],
            name=op.f(f"fk_{t}_shipment_line_id_shipment_lines"),
            ondelete="RESTRICT",
        ),
        sa.PrimaryKeyConstraint("id", name=op.f(f"pk_{t}")),
    )
    op.create_index(op.f(f"ix_{t}_tenant_id"), t, ["tenant_id"])
    op.create_index(op.f(f"ix_{t}_licence_id"), t, ["licence_id"])
    op.create_index(op.f(f"ix_{t}_shipment_id"), t, ["shipment_id"])
    op.create_index(op.f(f"ix_{t}_shipment_line_id"), t, ["shipment_line_id"])
    op.create_index(f"ix_{t}_licence", t, ["tenant_id", "licence_id", "created_at"])

    # ---------------------------------------------------------------- end-user statements
    t = "end_user_statements"
    op.create_table(
        t,
        sa.Column("licence_id", sa.Uuid(), nullable=True),
        sa.Column("party_id", sa.Uuid(), nullable=False),
        sa.Column("document_id", sa.Uuid(), nullable=False),
        sa.Column("signed_on", sa.Date(), nullable=True),
        sa.Column("valid_to", sa.Date(), nullable=True),
        *_record_columns(versioned=False),
        sa.CheckConstraint(
            "signed_on IS NULL OR valid_to IS NULL OR valid_to >= signed_on",
            name=op.f(f"ck_{t}_validity_order"),
        ),
        sa.ForeignKeyConstraint(
            ["licence_id"],
            ["export_licences.id"],
            name=op.f(f"fk_{t}_licence_id_export_licences"),
            ondelete="RESTRICT",
        ),
        sa.ForeignKeyConstraint(
            ["party_id"],
            ["parties.id"],
            name=op.f(f"fk_{t}_party_id_parties"),
            ondelete="RESTRICT",
        ),
        sa.ForeignKeyConstraint(
            ["document_id"],
            ["documents.id"],
            name=op.f(f"fk_{t}_document_id_documents"),
            ondelete="RESTRICT",
        ),
        sa.PrimaryKeyConstraint("id", name=op.f(f"pk_{t}")),
    )
    op.create_index(op.f(f"ix_{t}_tenant_id"), t, ["tenant_id"])
    op.create_index(op.f(f"ix_{t}_licence_id"), t, ["licence_id"])
    op.create_index(op.f(f"ix_{t}_party_id"), t, ["party_id"])
    op.create_index(op.f(f"ix_{t}_document_id"), t, ["document_id"])

    for table in NEW_TABLES:
        for stmt in tenant_rls_sql(table):
            op.execute(stmt)


def downgrade() -> None:
    # Dropping a table drops its indexes, constraints and policy with it.
    for table in reversed(NEW_TABLES):
        op.drop_table(table)
