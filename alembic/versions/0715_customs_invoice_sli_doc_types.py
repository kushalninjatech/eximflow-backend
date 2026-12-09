"""customs invoice and shipper's letter of instruction: the CUSTOMS_INV and SLI document types

Revision ID: 0715
Revises: 0736
Create Date: 2026-12-09

ADR 0710. `CUSTOMS_INV` (the invoice form destination customs ask for) and `SLI` (the shipper's
letter of instruction to the freight forwarder) become compose document types: two
`document_types` rows and the shared `document_type_code` CHECK lists, extended from the values
the database allows now (other migrations add values in parallel). Reversible: the downgrade
removes every tenant's generated documents, templates and variants of both types, then exactly
these values.
"""

from __future__ import annotations

import re
from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

revision: str = "0715"
down_revision: str | None = "0736"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None

DOC_TYPES = ("CUSTOMS_INV", "SLI")
DOC_TYPE_TABLES = ("document_templates", "generated_documents", "template_buyer_variants")

NEW_TYPES = """
INSERT INTO document_types
  (code, name, category, default_issuer_role, we_generate, directions, expected_fields,
   pack_code, description, sort_order, is_active)
VALUES
  ('CUSTOMS_INV', 'Customs invoice', 'customs', NULL, true, ARRAY['export']::varchar[],
   ARRAY['document.date','invoice.number','shipper.name','consignee.text','goods.description',
         'invoice.amount','invoice.currency']::varchar[],
   '_global',
   'Invoice in the form destination customs ask for: origin, HS and value per line, charges shown apart',
   646, true),
  ('SLI', 'Shipper''s letter of instruction', 'transport', NULL, true, ARRAY['export']::varchar[],
   ARRAY['document.date','shipper.name','consignee.text','goods.description',
         'goods.packages_count']::varchar[],
   '_global', 'The shipper''s instructions to the freight forwarder or airline', 647, true)
ON CONFLICT (code) DO NOTHING
"""


def _name(table: str) -> str:
    return f"ck_{table}_document_type_code_valid"


def _live_values(table: str) -> tuple[str, ...]:
    """The values the column's CHECK allows today (whatever migrations ran before)."""
    definition = (
        op.get_bind()
        .execute(
            sa.text(
                "SELECT pg_get_constraintdef(oid) FROM pg_constraint "
                "WHERE conname = :name AND conrelid = CAST(:table AS regclass)"
            ),
            {"name": _name(table), "table": table},
        )
        .scalar_one()
    )
    return tuple(dict.fromkeys(re.findall(r"'([^']+)'", str(definition))))


def _set(table: str, values: Sequence[str]) -> None:
    allowed = ", ".join(f"'{v}'" for v in values)
    op.execute(f"ALTER TABLE {table} DROP CONSTRAINT IF EXISTS {_name(table)}")
    op.execute(
        f"ALTER TABLE {table} ADD CONSTRAINT {_name(table)} "
        f"CHECK (document_type_code IN ({allowed}))"
    )


def _unforced(table: str, statement: str) -> None:
    """A statement over every tenant's rows: FORCE RLS hides them even from the owner, so it is
    lifted for this one statement, inside the migration's transaction."""
    op.execute(f"ALTER TABLE {table} NO FORCE ROW LEVEL SECURITY")
    op.execute(statement)
    op.execute(f"ALTER TABLE {table} FORCE ROW LEVEL SECURITY")


def upgrade() -> None:
    op.execute(NEW_TYPES)
    for table in DOC_TYPE_TABLES:
        current = _live_values(table)
        _set(table, (*current, *(v for v in DOC_TYPES if v not in current)))


def downgrade() -> None:
    # Deliberate, as in 0063: a downgrade removes every tenant's generated documents, templates
    # and variants of both types (the document types no longer exist).
    codes = ", ".join(f"'{c}'" for c in DOC_TYPES)
    for table in DOC_TYPE_TABLES:
        _unforced(table, f"DELETE FROM {table} WHERE document_type_code IN ({codes})")
        _set(table, tuple(v for v in _live_values(table) if v not in DOC_TYPES))
    # Kept while documents of the type exist (forced RLS hides them, so the foreign key decides).
    op.execute(
        "DO $$ BEGIN DELETE FROM document_types WHERE code IN ('CUSTOMS_INV', 'SLI'); "
        "EXCEPTION WHEN foreign_key_violation THEN NULL; END $$"
    )
