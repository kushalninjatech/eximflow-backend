"""documents gaps: beneficiary certificate and shipment advice join the generated documents

Revision ID: 0063
Revises: 0057
Create Date: 2026-12-02

ADRs 0124-0125 (Build 3, B3B documents-gaps).

- `generated_documents` and `document_templates` accept `BC` (beneficiary certificate) and
  `SHIPPING_ADVICE` (shipment advice).
- `document_types` gets `SHIPPING_ADVICE` (the code the LC parser already reads from 46A); `BC`
  exists since 0013.

CHECK value lists are extended from what the database allows *now* (other modules add values in
parallel migrations), and the downgrade removes only the values added here.
"""

from __future__ import annotations

import re
from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

revision: str = "0063"
down_revision: str | None = "0057"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None

NEW_TYPES = ("BC", "SHIPPING_ADVICE")
TABLES = ("document_templates", "generated_documents")
COLUMN = "document_type_code"

SHIPPING_ADVICE_TYPE = """
INSERT INTO document_types
  (code, name, category, default_issuer_role, we_generate, directions, expected_fields,
   pack_code, description, sort_order, is_active)
VALUES
  ('SHIPPING_ADVICE', 'Shipment advice', 'transport', NULL, true,
   ARRAY['export']::varchar[],
   ARRAY['document.date', 'transport.vessel', 'transport.bl_number',
         'transport.shipped_on_board_date', 'transport.etd', 'transport.eta',
         'container.numbers', 'invoice.number', 'invoice.amount', 'invoice.currency',
         'lc.number']::varchar[],
   '_global', 'Our notice to the buyer (or its insurer) that the goods are shipped', 355, true)
ON CONFLICT (code) DO NOTHING
"""


def _name(table: str) -> str:
    return f"ck_{table}_{COLUMN}_valid"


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
    op.execute(f"ALTER TABLE {table} ADD CONSTRAINT {_name(table)} CHECK ({COLUMN} IN ({allowed}))")


def _unforced(table: str, statement: str) -> None:
    """A statement over every tenant's rows: FORCE RLS hides them even from the owner, so it is
    lifted for this one statement, inside the migration's transaction."""
    op.execute(f"ALTER TABLE {table} NO FORCE ROW LEVEL SECURITY")
    op.execute(statement)
    op.execute(f"ALTER TABLE {table} FORCE ROW LEVEL SECURITY")


def upgrade() -> None:
    op.execute(SHIPPING_ADVICE_TYPE)
    for table in TABLES:
        current = _live_values(table)
        _set(table, (*current, *(v for v in NEW_TYPES if v not in current)))


def downgrade() -> None:
    gone = ", ".join(f"'{v}'" for v in NEW_TYPES)
    # Rows only these values allow go first (as migration 0053 does), then exactly these values
    # leave the constraints; values other modules added stay.
    for table in TABLES:
        _unforced(table, f"DELETE FROM {table} WHERE {COLUMN} IN ({gone})")
        _set(table, tuple(v for v in _live_values(table) if v not in NEW_TYPES))
    # Kept while documents of the type exist (forced RLS hides them from this role, so the
    # foreign key decides), as migration 0024 does for LC_COVER.
    op.execute(
        "DO $$ BEGIN DELETE FROM document_types WHERE code = 'SHIPPING_ADVICE'; "
        "EXCEPTION WHEN foreign_key_violation THEN NULL; END $$"
    )
