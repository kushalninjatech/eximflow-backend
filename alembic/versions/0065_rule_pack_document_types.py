"""document types every starter rule pack requires

Revision ID: 0065
Revises: 0060
Create Date: 2026-12-02

The starter rule packs (app/rules/starter/packs) require documents whose type codes were missing
from the global `document_types` registry: SDS (the registry only had the older `MSDS`),
REACH_CONF, ENS, ISF, EXPORT_DECL, IMPORT_DECL, CIM, API_WC, GMP_CERT, HALAL, KC_CERT, MILL_CERT and
ORGANIC_COI. A shipment's checklist then showed a requirement nobody could satisfy: uploading the
document with its type was refused ("We don't know the document type SDS"), so it stayed
`missing` and held the regulatory track back. Found by the core v1 acceptance test (step 7).

Reference data only (no tenant table). `MSDS` stays for documents already filed under it.

GMP_CERT, HALAL, KC_CERT and REACH_CONF are created by migration 0071 (product quality), which
runs first since integration; this migration neither inserts nor removes them.
"""

from __future__ import annotations

from collections.abc import Sequence

from alembic import op

revision: str = "0065"
down_revision: str | None = "0060"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None

_BOTH = "ARRAY['export', 'import']::varchar[]"
_CERT = "'certificate.number', 'certificate.issue_date', 'certificate.issuer'"
_GOODS = "'goods.description', 'goods.hs_code'"

# (code, name, category, issuer role, expected fields (SQL list), description, sort order)
TYPES: tuple[tuple[str, str, str, str | None, str, str, int], ...] = (
    (
        "SDS",
        "Safety data sheet",
        "regulatory",
        "supplier",
        "'document.date', 'certificate.issuer', 'goods.description', 'dg.un_number', "
        "'dg.proper_shipping_name', 'dg.class', 'dg.packing_group', 'dg.flash_point', "
        "'dg.marine_pollutant'",
        "GHS / REACH Annex II safety data sheet from the manufacturer",
        910,
    ),
    (
        "ENS",
        "Entry summary declaration (ICS2)",
        "customs",
        "shipping_line",
        "'customs.declaration_number', 'transport.vessel', 'transport.pol', 'transport.pod'",
        "Filed by the carrier before loading for goods entering the EU (ICS2)",
        912,
    ),
    (
        "ISF",
        "Importer security filing (10+2)",
        "customs",
        "customer",
        "'customs.declaration_number', 'transport.vessel', 'transport.pol', 'transport.pod'",
        "Filed by the US importer of record 24 hours before loading",
        913,
    ),
    (
        "EXPORT_DECL",
        "Export customs declaration",
        "customs",
        "customs_broker",
        f"'customs.declaration_number', 'invoice.number', {_GOODS}",
        "The export declaration as filed (shipping bill, MRN/EAD, EEI...)",
        914,
    ),
    (
        "IMPORT_DECL",
        "Import customs declaration",
        "customs",
        "customs_broker",
        f"'customs.declaration_number', 'invoice.number', {_GOODS}",
        "The import declaration as filed (bill of entry, entry summary...)",
        915,
    ),
    (
        "CIM",
        "Rail consignment note (CIM)",
        "transport",
        "other",
        "'document.date', 'transport.pol', 'transport.pod', 'goods.description'",
        "CIM/SMGS rail consignment note",
        916,
    ),
    (
        "API_WC",
        "Written confirmation for active substances",
        "regulatory",
        "certifying_body",
        f"{_CERT}, {_GOODS}",
        "EU written confirmation for active pharmaceutical ingredients (Directive 2011/62/EU)",
        917,
    ),
    (
        "MILL_CERT",
        "Mill test certificate (melt and pour)",
        "inspection",
        "supplier",
        f"{_CERT}, {_GOODS}",
        "Mill test certificate with melt and pour countries (steel and aluminium)",
        921,
    ),
    (
        "ORGANIC_COI",
        "Organic certificate of inspection",
        "regulatory",
        "certifying_body",
        f"{_CERT}, 'goods.description'",
        "Certificate of inspection for organic products (EU TRACES)",
        922,
    ),
)
CODES = tuple(t[0] for t in TYPES)


def _sql(value: str) -> str:
    return "'" + value.replace("'", "''") + "'"


def upgrade() -> None:
    rows = ",\n".join(
        f"  ({_sql(code)}, {_sql(name)}, {_sql(category)}, "
        f"{_sql(issuer) if issuer else 'NULL'}, false, {_BOTH}, ARRAY[{fields}]::varchar[], "
        f"'_global', {_sql(description)}, {order}, true)"
        for code, name, category, issuer, fields, description, order in TYPES
    )
    op.execute(
        "INSERT INTO document_types\n"
        "  (code, name, category, default_issuer_role, we_generate, directions, expected_fields,\n"
        "   pack_code, description, sort_order, is_active)\n"
        f"VALUES\n{rows}\nON CONFLICT (code) DO NOTHING"
    )


def downgrade() -> None:
    # Kept while documents of a type exist (forced RLS hides them from this role, so the foreign
    # key decides), as migrations 0024 and 0054 do.
    for code in CODES:
        op.execute(
            f"DO $$ BEGIN DELETE FROM document_types WHERE code = {_sql(code)}; "
            "EXCEPTION WHEN foreign_key_violation THEN NULL; END $$"
        )
