"""realisation request letter: the REALISATION_REQUEST document type and its subject column

Revision ID: 0465
Revises: 0611
Create Date: 2026-12-10

ADR 0375 (amended, #291). The letter to the bank about a realisation request is a compose
document drafted from the request, so:

- `generated_documents.realisation_request_id` (nullable FK, CASCADE like `inspection_id`) with an
  index, and the `has_subject` CHECK widened from its live definition (migration 0071 is the
  pattern; other migrations extend the same CHECK, so it is read, never rewritten from a list);
- the `REALISATION_REQUEST` document type: one `document_types` row and the shared
  `document_type_code` CHECK lists, extended from the values the database allows now.

Reversible: the downgrade removes every tenant's generated documents, templates and variants of
the type (FORCE ROW LEVEL SECURITY is lifted for those statements inside the migration's
transaction), then exactly this value, the CHECK term, the index and the column.
"""

from __future__ import annotations

import re
from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

revision: str = "0465"
down_revision: str | None = "0611"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None

DOC_TYPES = ("REALISATION_REQUEST",)
DOC_TYPE_TABLES = ("document_templates", "generated_documents", "template_buyer_variants")
HAS_SUBJECT = "ck_generated_documents_has_subject"
FK = "fk_generated_documents_realisation_request_id_realisation_requests"
INDEX = "ix_generated_documents_realisation_request"

NEW_TYPES = """
INSERT INTO document_types
  (code, name, category, default_issuer_role, we_generate, directions, expected_fields,
   pack_code, description, sort_order, is_active)
VALUES
  ('REALISATION_REQUEST', 'Letter to the bank: realisation request', 'financial', NULL, true,
   ARRAY['export']::varchar[], ARRAY['document.date', 'seller.name']::varchar[],
   '_global', 'Letter to the bank asking to extend, write off or reduce unrealised export proceeds',
   650, true)
ON CONFLICT (code) DO NOTHING
"""


def _name(table: str) -> str:
    return f"ck_{table}_document_type_code_valid"


def _live(table: str, name: str) -> str:
    return str(
        op.get_bind()
        .execute(
            sa.text(
                "SELECT pg_get_constraintdef(oid) FROM pg_constraint "
                "WHERE conname = :name AND conrelid = CAST(:table AS regclass)"
            ),
            {"name": name, "table": table},
        )
        .scalar_one()
    )


def _live_values(table: str) -> tuple[str, ...]:
    """The values the column's CHECK allows today (whatever migrations ran before)."""
    return tuple(dict.fromkeys(re.findall(r"'([^']+)'", _live(table, _name(table)))))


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
    op.add_column(
        "generated_documents", sa.Column("realisation_request_id", sa.Uuid(), nullable=True)
    )
    op.create_index(
        INDEX, "generated_documents", ["tenant_id", "realisation_request_id"], unique=False
    )
    op.create_foreign_key(
        op.f(FK),
        "generated_documents",
        "realisation_requests",
        ["realisation_request_id"],
        ["id"],
        ondelete="CASCADE",
    )
    subject = _live("generated_documents", HAS_SUBJECT).removeprefix("CHECK ")
    if "realisation_request_id" not in subject:
        op.execute(f"ALTER TABLE generated_documents DROP CONSTRAINT {HAS_SUBJECT}")
        op.execute(
            f"ALTER TABLE generated_documents ADD CONSTRAINT {HAS_SUBJECT} "
            f"CHECK ({subject} OR realisation_request_id IS NOT NULL)"
        )
    op.execute(NEW_TYPES)
    for table in DOC_TYPE_TABLES:
        current = _live_values(table)
        _set(table, (*current, *(v for v in DOC_TYPES if v not in current)))


def downgrade() -> None:
    codes = ", ".join(f"'{c}'" for c in DOC_TYPES)
    for table in DOC_TYPE_TABLES:
        _unforced(table, f"DELETE FROM {table} WHERE document_type_code IN ({codes})")
        _set(table, tuple(v for v in _live_values(table) if v not in DOC_TYPES))
    op.execute(
        "DO $$ BEGIN DELETE FROM document_types WHERE code = 'REALISATION_REQUEST'; "
        "EXCEPTION WHEN foreign_key_violation THEN NULL; END $$"
    )
    subject = _live("generated_documents", HAS_SUBJECT).removeprefix("CHECK ")
    restored = re.sub(r"\s+OR\s+\(?realisation_request_id IS NOT NULL\)?", "", subject)
    op.execute(f"ALTER TABLE generated_documents DROP CONSTRAINT {HAS_SUBJECT}")
    op.execute(f"ALTER TABLE generated_documents ADD CONSTRAINT {HAS_SUBJECT} CHECK {restored}")
    op.drop_constraint(op.f(FK), "generated_documents", type_="foreignkey")
    op.drop_index(INDEX, table_name="generated_documents")
    op.drop_column("generated_documents", "realisation_request_id")
