"""container load plan: typical capacities and the CLP document type

Revision ID: 0436
Revises: 0492
Create Date: 2026-12-04

ADR 0356. `container_types` gains two nullable columns, `max_payload_kg` and
`internal_volume_cbm`, filled for the size-types a carrier publishes figures for (below); every
other type stays null (unknown is never guessed, the load plan then shows no utilisation).
`CLP` (container load plan) becomes a compose document type: a `document_types` row and the
shared `document_type_code` CHECK lists, extended from the values the database allows now.

Source of the capacities: Maersk, "What is the weight limit for the cargo?" (FAQ,
https://www.maersk.com/support/faqs/cargo-weight-limit), table of maximum payload and capacity by
container type. Carriers and manufacturers differ by a few hundred kg / tenths of a m3, so the API
calls these "typical".

  22G1  20' standard, steel           28300 kg  33.2 m3
  42G1  40' standard, steel           28870 kg  67.7 m3
  45G1  40' high cube, steel          28690 kg  76.4 m3
  L5G1  45' high cube, steel          27650 kg  86.0 m3
  22R1  20' standard reefer           27770 kg  28.3 m3
  45R1  40' high cube standard reefer 29670 kg  67.5 m3
  22U1  20' open top                  28310 kg  (volume not published)
  45U1  40' open top high cube        28400 kg  (volume not published)

TODO(verify): container capacities are typical carrier figures; confirm per carrier and unit.
"""

from __future__ import annotations

import re
from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

revision: str = "0436"
down_revision: str | None = "0492"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None

DOC_TYPE = "CLP"
DOC_TYPE_TABLES = ("document_templates", "generated_documents", "template_buyer_variants")

# (code, max payload kg, internal volume m3 or None)
CAPACITIES: tuple[tuple[str, str, str | None], ...] = (
    ("22G1", "28300", "33.200"),
    ("42G1", "28870", "67.700"),
    ("45G1", "28690", "76.400"),
    ("L5G1", "27650", "86.000"),
    ("22R1", "27770", "28.300"),
    ("45R1", "29670", "67.500"),
    ("22U1", "28310", None),
    ("45U1", "28400", None),
)

CLP_TYPE = """
INSERT INTO document_types
  (code, name, category, default_issuer_role, we_generate, directions, expected_fields,
   pack_code, description, sort_order, is_active)
VALUES
  ('CLP', 'Container load plan', 'transport', NULL, true, ARRAY['export']::varchar[],
   ARRAY['document.date', 'container.numbers']::varchar[],
   '_global', 'What goes into which container: packages, weights, volumes and load warnings',
   356, true)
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
    op.add_column("container_types", sa.Column("max_payload_kg", sa.Numeric(10, 2)))
    op.add_column("container_types", sa.Column("internal_volume_cbm", sa.Numeric(8, 3)))
    op.create_check_constraint(
        "ck_container_types_capacity_positive",
        "container_types",
        "(max_payload_kg IS NULL OR max_payload_kg > 0)"
        " AND (internal_volume_cbm IS NULL OR internal_volume_cbm > 0)",
    )
    for code, payload, volume in CAPACITIES:
        op.execute(
            sa.text(
                "UPDATE container_types SET max_payload_kg = CAST(:payload AS numeric),"
                " internal_volume_cbm = CAST(:volume AS numeric) WHERE code = :code"
            ).bindparams(code=code, payload=payload, volume=volume)
        )
    op.execute(CLP_TYPE)
    for table in DOC_TYPE_TABLES:
        current = _live_values(table)
        _set(table, (*current, *(v for v in (DOC_TYPE,) if v not in current)))


def downgrade() -> None:
    # Deliberate, as in 0063: a downgrade removes every tenant's generated CLP documents, templates
    # and variants (the document type no longer exists); that data loss is the price of going back.
    for table in DOC_TYPE_TABLES:
        _unforced(table, f"DELETE FROM {table} WHERE document_type_code = '{DOC_TYPE}'")
        _set(table, tuple(v for v in _live_values(table) if v != DOC_TYPE))
    # Kept while documents of the type exist (forced RLS hides them, so the foreign key decides).
    op.execute(
        "DO $$ BEGIN DELETE FROM document_types WHERE code = 'CLP'; "
        "EXCEPTION WHEN foreign_key_violation THEN NULL; END $$"
    )
    op.drop_constraint("ck_container_types_capacity_positive", "container_types", type_="check")
    op.drop_column("container_types", "internal_volume_cbm")
    op.drop_column("container_types", "max_payload_kg")
