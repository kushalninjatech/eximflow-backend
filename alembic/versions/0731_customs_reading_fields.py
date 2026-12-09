"""customs reading fields: the broker's checklist and the filed export declaration are read in full

Revision ID: 0731
Revises: 0701
Create Date: 2026-12-09

Ticket #701 (ADR 0720). Reference data only (`canonical_fields`, `document_types`: no tenant
column, reference RLS as in 0013); no tenant data is touched.

- 14 new canonical fields (generic keys; India's names are only in labels): the exporter's
  customs registration, tax number and bank code; declared customs value (in both currencies),
  exchange rate, export tax basis and amount, the duty-remission and exporter declarations; per
  item the scheme code, duty remission, drawback and drawback serial number. `ON CONFLICT (key)
  DO NOTHING`: a key already on the database keeps its row.
- `document_types.expected_fields` of `CUSTOMS_CHECKLIST` (0054) and `EXPORT_DECL` (0065)
  become one shared list, so Document reading (suggest mode, ADR 0048) reads all of it.

Downgrade puts both lists back exactly as they were and deletes each new canonical field that no
`document_fields` row uses (a used key stays: the foreign key decides, as in 0054).
"""

from __future__ import annotations

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

revision: str = "0731"
down_revision: str | None = "0701"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None

# key, label, data_type, normalizer, field_group, is_row_field, is_high_stakes, sort_order
CANONICAL_FIELDS: tuple[tuple[str, str, str, str | None, str, bool, bool, int], ...] = (
    ("shipper.customs_id", "Exporter's customs registration (IEC, EORI…)", "code",
     "upper_strip_space", "parties", False, True, 931),
    ("shipper.tax_id", "Exporter's tax number (GSTIN, VAT…)", "code",
     "upper_strip_space", "parties", False, True, 932),
    ("shipper.bank_code", "Exporter's bank code with customs (AD code…)", "code",
     "upper_strip_space", "parties", False, True, 933),
    ("customs.value", "Declared customs value", "money", "money", "customs", False, True, 934),
    ("customs.value_local", "Declared value in local currency", "money", "money",
     "customs", False, False, 935),
    ("customs.exchange_rate", "Exchange rate used by customs", "number", "decimal",
     "customs", False, False, 936),
    ("customs.export_tax_basis", "Export tax treatment (LUT, bond, tax paid)", "text",
     "upper_collapse_ws", "customs", False, False, 937),
    ("customs.export_tax_amount", "Export tax paid (IGST…)", "money", "money",
     "customs", False, True, 938),
    ("customs.duty_remission_claimed", "Duty remission declared (RoDTEP…)", "boolean", None,
     "customs", False, True, 939),
    ("customs.exporter_declaration", "Exporter's declaration given", "boolean", None,
     "customs", False, False, 940),
    ("line.scheme_code", "Item scheme code", "code", "upper_strip_space", "lines", True, False,
     941),
    ("line.duty_remission_amount", "Item duty remission (RoDTEP…)", "money", "money", "lines",
     True, True, 942),
    ("line.drawback_amount", "Item drawback", "money", "money", "lines", True, True, 943),
    ("line.drawback_serial_no", "Item drawback serial number", "code", "upper_strip_space",
     "lines", True, False, 944),
)  # fmt: skip

EXPECTED_FIELDS: tuple[str, ...] = (
    "customs.declaration_number", "customs.declaration_date", "customs.office", "invoice.number",
    "invoice.date", "invoice.currency", "invoice.amount", "incoterm", "customs.value",
    "customs.value_local", "customs.exchange_rate", "shipper.name", "shipper.customs_id",
    "shipper.tax_id", "shipper.bank_code", "buyer.name", "consignee.text", "transport.pol",
    "transport.pod", "goods.destination_country", "goods.hs_code", "goods.packages_count",
    "goods.net_weight_kg", "goods.gross_weight_kg", "goods.marks", "customs.export_tax_basis",
    "customs.export_tax_amount", "customs.duty_remission_claimed", "customs.exporter_declaration",
    "line.description", "line.hs_code", "line.quantity", "line.amount", "line.scheme_code",
    "line.duty_remission_amount", "line.drawback_amount", "line.drawback_serial_no",
)  # fmt: skip

# What the two types held before this migration (0054, 0065).
PREVIOUS: dict[str, tuple[str, ...]] = {
    "CUSTOMS_CHECKLIST": (
        "customs.declaration_number", "invoice.number", "invoice.amount", "invoice.currency",
        "goods.hs_code", "goods.packages_count", "goods.gross_weight_kg",
    ),
    "EXPORT_DECL": (
        "customs.declaration_number", "invoice.number", "goods.description", "goods.hs_code",
    ),
}  # fmt: skip


def _set_expected(code: str, fields: Sequence[str]) -> None:
    op.execute(
        sa.text(
            "UPDATE document_types SET expected_fields = CAST(:fields AS varchar[]) "
            "WHERE code = :code"
        ).bindparams(fields=list(fields), code=code)
    )


def upgrade() -> None:
    for key, label, data_type, normalizer, group, is_row, high, order in CANONICAL_FIELDS:
        op.execute(
            sa.text(
                "INSERT INTO canonical_fields (key, label, data_type, normalizer, master_source,"
                " field_group, is_row_field, is_high_stakes, is_sensitive, sort_order)"
                " VALUES (:key, :label, :data_type, :normalizer, NULL, :grp, :is_row, :high,"
                " false, :order) ON CONFLICT (key) DO NOTHING"
            ).bindparams(
                key=key, label=label, data_type=data_type, normalizer=normalizer, grp=group,
                is_row=is_row, high=high, order=order,
            )
        )  # fmt: skip
    for code in PREVIOUS:
        _set_expected(code, EXPECTED_FIELDS)


def downgrade() -> None:
    for code, fields in PREVIOUS.items():
        _set_expected(code, fields)
    # One key at a time: a key some document_fields row uses stays (forced RLS hides the rows
    # from this role, so the foreign key decides) and the others still go.
    for key, *_ in CANONICAL_FIELDS:
        op.execute(
            f"DO $$ BEGIN DELETE FROM canonical_fields WHERE key = '{key}'; "
            "EXCEPTION WHEN foreign_key_violation THEN NULL; END $$"
        )
