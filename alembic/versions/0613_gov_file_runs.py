"""government data files: gov_file_runs and the GOV_FILE document type

Revision ID: 0613
Revises: 0603
Create Date: 2026-12-09

Written by hand (#339, ADR 0396).

- `gov_file_runs` (tenant, forced RLS): one row per file drafted for a government portal or
  response file read back, with its counts and per-record problems. `document_id` points at the
  drafted file (`ON DELETE SET NULL`).
- Document type `GOV_FILE` ("Government portal file"): a drafted portal file is stored once and
  linked to each record through `file_links`. Not a compose template (`we_generate = false`), so
  the generated-document CHECK lists (see 0441) are not extended.

Reversible: the downgrade drops the table (its foreign key goes with it), retypes every tenant's
`GOV_FILE` documents to `OTHER` (as 0585 does: the files and the links pointing at them stay),
then removes exactly this row.
"""

from __future__ import annotations

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects import postgresql

from app.db.rls import tenant_rls_sql

revision: str = "0613"
down_revision: str | None = "0603"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None

TABLE = "gov_file_runs"
DOC_TYPE = "GOV_FILE"
DIRECTIONS = ("export_file", "import_response")
RECORD_TYPES = ("invoice", "shipment")

GOV_FILE_TYPE = """
INSERT INTO document_types
  (code, name, category, default_issuer_role, we_generate, directions, expected_fields,
   pack_code, description, sort_order, is_active)
VALUES
  ('GOV_FILE', 'Government portal file', 'regulatory', NULL, false,
   ARRAY['export', 'import']::varchar[],
   ARRAY['document.number', 'document.date']::varchar[],
   '_global',
   'A data file drafted from the records for a person to upload on a government portal '
   '(an e-invoice or e-way bill upload file, for example). EximFlow never submits it.',
   362, true)
ON CONFLICT (code) DO NOTHING
"""


def _in(values: Sequence[str]) -> str:
    return ", ".join(f"'{v}'" for v in values)


def _unforced(table: str, statement: str) -> None:
    """A statement over every tenant's rows: FORCE RLS hides them even from the owner, so it is
    lifted for this one statement, inside the migration's transaction."""
    op.execute(f"ALTER TABLE {table} NO FORCE ROW LEVEL SECURITY")
    op.execute(statement)
    op.execute(f"ALTER TABLE {table} FORCE ROW LEVEL SECURITY")


def upgrade() -> None:
    op.execute(GOV_FILE_TYPE)
    op.create_table(
        TABLE,
        sa.Column("id", sa.Uuid(), nullable=False),
        sa.Column("tenant_id", sa.Uuid(), nullable=False),
        sa.Column(
            "created_at",
            sa.DateTime(timezone=True),
            server_default=sa.text("now()"),
            nullable=False,
        ),
        sa.Column(
            "updated_at",
            sa.DateTime(timezone=True),
            server_default=sa.text("now()"),
            nullable=False,
        ),
        sa.Column("created_by", sa.Uuid(), nullable=True),
        sa.Column("updated_by", sa.Uuid(), nullable=True),
        sa.Column("kind_code", sa.String(length=48), nullable=False),
        sa.Column("pack_code", sa.String(length=16), nullable=False),
        sa.Column("direction", sa.String(length=16), nullable=False),
        sa.Column("record_type", sa.String(length=16), nullable=False),
        sa.Column("record_ids", postgresql.ARRAY(sa.Uuid()), nullable=False),
        sa.Column("document_id", sa.Uuid(), nullable=True),
        sa.Column("row_count", sa.Integer(), nullable=False),
        sa.Column("applied_count", sa.Integer(), nullable=False),
        sa.Column("problem_count", sa.Integer(), nullable=False),
        sa.Column(
            "problems",
            postgresql.JSONB(astext_type=sa.Text()),
            server_default=sa.text("'[]'::jsonb"),
            nullable=False,
        ),
        sa.CheckConstraint(
            f"direction IN ({_in(DIRECTIONS)})", name=op.f(f"ck_{TABLE}_direction_valid")
        ),
        sa.CheckConstraint(
            f"record_type IN ({_in(RECORD_TYPES)})", name=op.f(f"ck_{TABLE}_record_type_valid")
        ),
        sa.CheckConstraint(
            "row_count >= 0 AND applied_count >= 0 AND problem_count >= 0",
            name=op.f(f"ck_{TABLE}_counts_non_negative"),
        ),
        sa.ForeignKeyConstraint(
            ["document_id"],
            ["documents.id"],
            name=op.f(f"fk_{TABLE}_document_id_documents"),
            ondelete="SET NULL",
        ),
        sa.PrimaryKeyConstraint("id", name=op.f(f"pk_{TABLE}")),
    )
    op.create_index(op.f(f"ix_{TABLE}_tenant_id"), TABLE, ["tenant_id"])
    op.create_index(
        "ix_gov_file_runs_recent", TABLE, ["tenant_id", sa.text("created_at DESC"), "id"]
    )
    op.create_index("ix_gov_file_runs_kind", TABLE, ["tenant_id", "kind_code"])
    for statement in tenant_rls_sql(TABLE):
        op.execute(statement)


def downgrade() -> None:
    # The runs go first: they point at GOV_FILE documents (dropping the table drops its key,
    # indexes, grants and policy with it).
    op.drop_table(TABLE)
    # Deliberate, as in 0585: stored portal files become `OTHER` documents (deleting them would
    # lose customer files and trip the RESTRICT keys of their file links).
    _unforced(
        "documents",
        f"UPDATE documents SET document_type_code = 'OTHER' WHERE document_type_code = '{DOC_TYPE}'",
    )
    op.execute(f"DELETE FROM document_types WHERE code = '{DOC_TYPE}'")
