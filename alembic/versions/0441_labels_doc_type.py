"""package labels: the LABELS document type

Revision ID: 0441
Revises: 0433
Create Date: 2026-12-04

ADR 0360. `LABELS` (carton, drum and pallet labels printed from the packing list) becomes a
compose document type: a `document_types` row and the shared `document_type_code` CHECK lists,
extended from the values the database allows now (other migrations add values in parallel).
Reversible: the downgrade removes every tenant's generated LABELS documents, templates and
variants, then exactly this value.
"""

from __future__ import annotations

import re
from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

revision: str = "0441"
down_revision: str | None = "0433"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None

DOC_TYPE = "LABELS"
DOC_TYPE_TABLES = ("document_templates", "generated_documents", "template_buyer_variants")

LABELS_TYPE = """
INSERT INTO document_types
  (code, name, category, default_issuer_role, we_generate, directions, expected_fields,
   pack_code, description, sort_order, is_active)
VALUES
  ('LABELS', 'Package labels', 'transport', NULL, true, ARRAY['export']::varchar[],
   ARRAY['document.date']::varchar[],
   '_global', 'Shipping marks and package labels for cartons, drums and pallets, from the packing list',
   360, true)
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
    op.execute(LABELS_TYPE)
    for table in DOC_TYPE_TABLES:
        current = _live_values(table)
        _set(table, (*current, *(v for v in (DOC_TYPE,) if v not in current)))


def downgrade() -> None:
    # Deliberate, as in 0063: a downgrade removes every tenant's generated LABELS documents,
    # templates and variants (the document type no longer exists).
    for table in DOC_TYPE_TABLES:
        _unforced(table, f"DELETE FROM {table} WHERE document_type_code = '{DOC_TYPE}'")
        _set(table, tuple(v for v in _live_values(table) if v != DOC_TYPE))
    # Kept while documents of the type exist (forced RLS hides them, so the foreign key decides).
    op.execute(
        "DO $$ BEGIN DELETE FROM document_types WHERE code = 'LABELS'; "
        "EXCEPTION WHEN foreign_key_violation THEN NULL; END $$"
    )
