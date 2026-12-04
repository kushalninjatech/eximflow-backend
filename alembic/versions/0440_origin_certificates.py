"""origin certificates: certificates of origin per shipment and their lines

Revision ID: 0440
Revises: 0520
Create Date: 2026-12-05

Written by hand (#317, BM-104, ADR 0359).

`down_revision` is "0520", not the "0075" the ticket reserved: "0075" was the head when the ticket
was written and the chain has moved on; one head on the branch (ADR 0006).

- New tenant tables (forced RLS): `origin_certificates` (a certificate of origin per shipment:
  kind, form, agreement, issuing body, countries, status and its application / issue facts) and
  `origin_certificate_lines` (the shipment lines it covers, with the origin and criterion the
  person states; deleted with their certificate).
- `document_types` gains `COO_CERT`: the issued certificate as received from the issuing body
  (uploaded, never generated), linked from `origin_certificates.issued_document_id`.
"""

from __future__ import annotations

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

from app.db.rls import tenant_rls_sql

revision: str = "0440"
down_revision: str | None = "0520"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None

CERTS = "origin_certificates"
LINES = "origin_certificate_lines"
KINDS = ("non_preferential", "preferential")
STATUSES = ("draft", "applied", "issued", "rejected", "cancelled")

COO_CERT_TYPE = """
INSERT INTO document_types
  (code, name, category, default_issuer_role, we_generate, directions, expected_fields,
   pack_code, description, sort_order, is_active)
VALUES
  ('COO_CERT', 'Certificate of origin (issued)', 'origin', 'certifying_body', false,
   ARRAY['export', 'import']::varchar[],
   ARRAY['document.number', 'document.date', 'shipper.name', 'consignee.text',
         'goods.description', 'goods.hs_code', 'goods.origin_country']::varchar[],
   '_global', 'The certificate of origin the issuing body issued, with its number', 359, true)
ON CONFLICT (code) DO NOTHING
"""


def _in(column: str, values: Sequence[str]) -> str:
    return f"{column} IN ({', '.join(repr(v) for v in values)})"


def upgrade() -> None:
    op.execute(COO_CERT_TYPE)

    op.create_table(
        CERTS,
        sa.Column("shipment_id", sa.Uuid(), nullable=False),
        sa.Column("kind", sa.String(length=20), nullable=False),
        sa.Column("form_code", sa.String(length=30), nullable=False),
        sa.Column("form_name", sa.String(length=160), nullable=False),
        sa.Column("agreement_code", sa.String(length=30), nullable=True),
        sa.Column("issuing_body_party_id", sa.Uuid(), nullable=True),
        sa.Column("exporting_country", sa.CHAR(length=2), nullable=False),
        sa.Column("importing_country", sa.CHAR(length=2), nullable=False),
        sa.Column("status", sa.String(length=10), nullable=False),
        sa.Column("applied_on", sa.Date(), nullable=True),
        sa.Column("application_ref", sa.String(length=60), nullable=True),
        sa.Column("certificate_no", sa.String(length=60), nullable=True),
        sa.Column("issued_on", sa.Date(), nullable=True),
        sa.Column("issued_document_id", sa.Uuid(), nullable=True),
        sa.Column("reason", sa.Text(), nullable=True),
        sa.Column("worksheet_ref", sa.String(length=80), nullable=True),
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
        sa.Column("version", sa.Integer(), nullable=False),
        sa.Column("archived_at", sa.DateTime(timezone=True), nullable=True),
        sa.CheckConstraint(_in("kind", KINDS), name=op.f("ck_origin_certificates_kind_valid")),
        sa.CheckConstraint(
            _in("status", STATUSES), name=op.f("ck_origin_certificates_status_valid")
        ),
        sa.CheckConstraint(
            "kind <> 'preferential' OR agreement_code IS NOT NULL",
            name=op.f("ck_origin_certificates_preferential_agreement"),
        ),
        sa.CheckConstraint(
            "status <> 'issued' OR (certificate_no IS NOT NULL AND issued_on IS NOT NULL)",
            name=op.f("ck_origin_certificates_issued_has_number"),
        ),
        sa.CheckConstraint(
            "status NOT IN ('rejected', 'cancelled') OR reason IS NOT NULL",
            name=op.f("ck_origin_certificates_closed_reason"),
        ),
        sa.CheckConstraint(
            "exporting_country ~ '^[A-Z]{2}$'",
            name=op.f("ck_origin_certificates_exporting_country_format"),
        ),
        sa.CheckConstraint(
            "importing_country ~ '^[A-Z]{2}$'",
            name=op.f("ck_origin_certificates_importing_country_format"),
        ),
        sa.ForeignKeyConstraint(
            ["shipment_id"],
            ["shipments.id"],
            name=op.f("fk_origin_certificates_shipment_id_shipments"),
            ondelete="RESTRICT",
        ),
        sa.ForeignKeyConstraint(
            ["issuing_body_party_id"],
            ["parties.id"],
            name=op.f("fk_origin_certificates_issuing_body_party_id_parties"),
            ondelete="RESTRICT",
        ),
        sa.ForeignKeyConstraint(
            ["issued_document_id"],
            ["documents.id"],
            name=op.f("fk_origin_certificates_issued_document_id_documents"),
            ondelete="RESTRICT",
        ),
        sa.PrimaryKeyConstraint("id", name=op.f("pk_origin_certificates")),
    )
    op.create_index(op.f("ix_origin_certificates_tenant_id"), CERTS, ["tenant_id"])
    op.create_index(
        op.f("ix_origin_certificates_issuing_body_party_id"), CERTS, ["issuing_body_party_id"]
    )
    op.create_index(
        op.f("ix_origin_certificates_issued_document_id"), CERTS, ["issued_document_id"]
    )
    op.create_index("ix_origin_certificates_shipment", CERTS, ["shipment_id", "created_at"])

    op.create_table(
        LINES,
        sa.Column("certificate_id", sa.Uuid(), nullable=False),
        sa.Column("shipment_line_id", sa.Uuid(), nullable=False),
        sa.Column("origin_country", sa.CHAR(length=2), nullable=False),
        sa.Column("origin_criterion", sa.String(length=10), nullable=True),
        sa.Column("tenant_id", sa.Uuid(), nullable=False),
        sa.CheckConstraint(
            "origin_country ~ '^[A-Z]{2}$'",
            name=op.f("ck_origin_certificate_lines_origin_country_format"),
        ),
        sa.CheckConstraint(
            "origin_criterion IS NULL OR length(btrim(origin_criterion)) > 0",
            name=op.f("ck_origin_certificate_lines_origin_criterion_not_blank"),
        ),
        sa.ForeignKeyConstraint(
            ["certificate_id"],
            ["origin_certificates.id"],
            name=op.f("fk_origin_certificate_lines_certificate_id_origin_certificates"),
            ondelete="CASCADE",
        ),
        sa.ForeignKeyConstraint(
            ["shipment_line_id"],
            ["shipment_lines.id"],
            name=op.f("fk_origin_certificate_lines_shipment_line_id_shipment_lines"),
            ondelete="RESTRICT",
        ),
        sa.PrimaryKeyConstraint(
            "certificate_id", "shipment_line_id", name=op.f("pk_origin_certificate_lines")
        ),
    )
    op.create_index(op.f("ix_origin_certificate_lines_tenant_id"), LINES, ["tenant_id"])
    op.create_index(
        op.f("ix_origin_certificate_lines_shipment_line_id"), LINES, ["shipment_line_id"]
    )

    for table in (CERTS, LINES):
        for statement in tenant_rls_sql(table):
            op.execute(statement)


def downgrade() -> None:
    op.drop_table(LINES)
    op.drop_table(CERTS)
    # Kept while documents of the type exist (forced RLS hides them, so the foreign key decides).
    op.execute(
        "DO $$ BEGIN DELETE FROM document_types WHERE code = 'COO_CERT'; "
        "EXCEPTION WHEN foreign_key_violation THEN NULL; END $$"
    )
