"""destination requirements: the CBAM_EMISSIONS and UFLPA_TRACE document types

Revision ID: 0790
Revises: 0700
Create Date: 2026-12-10

Written by hand (#132). The EU and US starter rule packs ask for two documents the registry
didn't know (`tests/integration/documents/test_rule_pack_document_types.py`):

- `CBAM_EMISSIONS` ("CBAM embedded-emissions data"): the producer's installation data on the
  emissions embedded in CBAM goods (Reg. (EU) 2023/956 Annex I goods), used by the EU importer's
  CBAM declaration;
- `UFLPA_TRACE` ("UFLPA supply-chain tracing evidence"): what a US importer shows to rebut the
  UFLPA forced-labour presumption.

Both are received, never generated (`we_generate = false`), so the generated-document CHECK lists
(see 0441) are not extended. Expected fields are canonical keys only (`document.date`,
`goods.description`, plus `goods.hs_code` for CBAM): every type must name at least one.

Reversible: the downgrade retypes every tenant's stored documents of these types to `OTHER` (as
0585 and 0072 do: the files and the records pointing at them stay), then removes exactly these
rows. Requirement rows keep their code: they have no foreign key (ADR 0041).
"""

from __future__ import annotations

from collections.abc import Sequence

from alembic import op

revision: str = "0790"
down_revision: str | None = "0700"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None

DOC_TYPES = ("CBAM_EMISSIONS", "UFLPA_TRACE")

INSERT_TYPES = """
INSERT INTO document_types
  (code, name, category, default_issuer_role, we_generate, directions, expected_fields,
   pack_code, description, sort_order, is_active)
VALUES
  ('CBAM_EMISSIONS', 'CBAM embedded-emissions data', 'regulatory', 'supplier', false,
   ARRAY['export', 'import']::varchar[],
   ARRAY['document.date', 'goods.description', 'goods.hs_code']::varchar[], '_global',
   'The producing installation''s data on the emissions embedded in CBAM goods, for the EU '
   'importer''s CBAM declaration',
   362, true),
  ('UFLPA_TRACE', 'UFLPA supply-chain tracing evidence', 'regulatory', 'supplier', false,
   ARRAY['export', 'import']::varchar[],
   ARRAY['document.date', 'goods.description']::varchar[], '_global',
   'Supply-chain tracing documents showing where the goods and their inputs were made, to rebut '
   'the UFLPA forced-labour presumption at US entry',
   363, true)
ON CONFLICT (code) DO NOTHING
"""


def _unforced(table: str, statement: str) -> None:
    """A statement over every tenant's rows: FORCE RLS hides them even from the owner, so it is
    lifted for this one statement, inside the migration's transaction."""
    op.execute(f"ALTER TABLE {table} NO FORCE ROW LEVEL SECURITY")
    op.execute(statement)
    op.execute(f"ALTER TABLE {table} FORCE ROW LEVEL SECURITY")


def upgrade() -> None:
    op.execute(INSERT_TYPES)


def downgrade() -> None:
    codes = ", ".join(f"'{c}'" for c in DOC_TYPES)
    # Deliberate, as in 0585: stored documents become `OTHER` (deleting them would lose customer
    # files and trip the RESTRICT foreign keys of links, sets and filings).
    _unforced(
        "documents",
        f"UPDATE documents SET document_type_code = 'OTHER' WHERE document_type_code IN ({codes})",
    )
    op.execute(f"DELETE FROM document_types WHERE code IN ({codes})")
