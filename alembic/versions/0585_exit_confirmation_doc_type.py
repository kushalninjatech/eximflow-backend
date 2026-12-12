"""customs exit confirmation: the EXIT_CONFIRMATION document type

Revision ID: 0585
Revises: 0586
Create Date: 2026-12-05

Written by hand (#513). `EXIT_CONFIRMATION` ("Customs exit confirmation") is customs' own proof
that the goods left the territory (EU certification of exit, UAE export certificate, Polish
electronic exit document, Indian export manifest or report, Egyptian Form 13 export certificate),
kept apart from the export declaration (`CUSTOMS_DEC`). One generic code: each pack's evidence
rule names the local document.

A received document, never generated (`we_generate = false`), so the generated-document
`document_type_code` CHECK lists (see 0441) are not extended. `documents.document_type_code` is a
foreign key to `document_types.code`, so the row alone lets uploads use the type.

Reversible: the downgrade retypes every tenant's stored exit confirmations to `OTHER` (as 0072
does: the files and the records pointing at them stay), then removes exactly this row.
Requirement rows keep their code: they have no foreign key and may name types outside the
registry (ADR 0041).
"""

from __future__ import annotations

from collections.abc import Sequence

from alembic import op

revision: str = "0585"
down_revision: str | None = "0586"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None

DOC_TYPE = "EXIT_CONFIRMATION"

EXIT_CONFIRMATION_TYPE = """
INSERT INTO document_types
  (code, name, category, default_issuer_role, we_generate, directions, expected_fields,
   pack_code, description, sort_order, is_active)
VALUES
  ('EXIT_CONFIRMATION', 'Customs exit confirmation', 'customs', NULL, false,
   ARRAY['export']::varchar[],
   ARRAY['customs.declaration_number', 'customs.declaration_date', 'customs.office',
         'customs.release_date', 'document.date']::varchar[],
   '_global',
   'Customs confirmation that the goods left the territory: the exit notification or '
   'certification of exit, an exit or export certificate, or the carrier''s export manifest '
   'or report',
   361, true)
ON CONFLICT (code) DO NOTHING
"""


def _unforced(table: str, statement: str) -> None:
    """A statement over every tenant's rows: FORCE RLS hides them even from the owner, so it is
    lifted for this one statement, inside the migration's transaction."""
    op.execute(f"ALTER TABLE {table} NO FORCE ROW LEVEL SECURITY")
    op.execute(statement)
    op.execute(f"ALTER TABLE {table} FORCE ROW LEVEL SECURITY")


def upgrade() -> None:
    op.execute(EXIT_CONFIRMATION_TYPE)


def downgrade() -> None:
    # Deliberate, as in 0072: stored exit confirmations become `OTHER` documents (deleting them
    # would lose customer files and trip the RESTRICT foreign keys of links, sets and filings).
    _unforced(
        "documents",
        f"UPDATE documents SET document_type_code = 'OTHER' WHERE document_type_code = '{DOC_TYPE}'",
    )
    op.execute(f"DELETE FROM document_types WHERE code = '{DOC_TYPE}'")
