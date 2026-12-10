"""pack letters: the CB_AUTH and AD_LETTER document types (India pack documents)

Revision ID: 0718
Revises: 0708
Create Date: 2026-12-10

ADR 0710 ("CB_AUTH and AD_LETTER"). The letter of authority to the customs broker (`CB_AUTH`) and
the letters to the authorised dealer bank (`AD_LETTER`: bill submission, IRM realisation, EDPMS
closure) become compose document types: one `document_types` row each (pack `IN`) and the shared
`document_type_code` CHECK lists, extended from the values the database allows now (other
migrations add values in parallel, as in 0717). Reversible: the downgrade removes every tenant's
generated documents, templates and variants of the types, then exactly these values.
"""

from __future__ import annotations

import re
from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

revision: str = "0718"
down_revision: str | None = "0708"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None

DOC_TYPES = ("CB_AUTH", "AD_LETTER")
DOC_TYPE_TABLES = ("document_templates", "generated_documents", "template_buyer_variants")

NEW_TYPES = """
INSERT INTO document_types
  (code, name, category, default_issuer_role, we_generate, directions, expected_fields,
   pack_code, description, sort_order, is_active)
VALUES
  ('CB_AUTH', 'Letter of authority to the customs broker', 'customs', NULL, true,
   ARRAY['export']::varchar[], ARRAY['document.date','shipper.name']::varchar[], 'IN',
   'The exporter''s authorisation for its customs broker (India)', 650, true),
  ('AD_LETTER', 'Letter to the AD bank', 'financial', NULL, true, ARRAY['export']::varchar[],
   ARRAY['document.date','invoice.number']::varchar[], 'IN',
   'Requests to the authorised dealer bank: bill submission, IRM realisation, EDPMS closure (India)',
   651, true)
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
    # Deliberate, as in 0063 and 0717: a downgrade removes every tenant's generated documents,
    # templates and variants of the types (the document types no longer exist).
    codes = ", ".join(f"'{c}'" for c in DOC_TYPES)
    for table in DOC_TYPE_TABLES:
        _unforced(table, f"DELETE FROM {table} WHERE document_type_code IN ({codes})")
        _set(table, tuple(v for v in _live_values(table) if v not in DOC_TYPES))
    # Kept while documents of the types exist (forced RLS hides them, so the foreign key decides).
    for code in DOC_TYPES:
        op.execute(
            f"DO $$ BEGIN DELETE FROM document_types WHERE code = '{code}'; "
            "EXCEPTION WHEN foreign_key_violation THEN NULL; END $$"
        )
