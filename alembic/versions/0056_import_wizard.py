"""import wizard: validate, fix rows, confirm; contacts kind

Revision ID: 0056
Revises: 0040
Create Date: 2026-12-01

ADR 0106, 0107. No new tables.
- `import_rows`: `version` (If-Match on a row fix), `edits` (a person's values per field) and
  `parent_id` (the party of an imported contact).
- Row statuses: `error` becomes `invalid`; new `valid` (checked, not created yet). Plain-text
  errors become `{field, code, message}` objects; import summaries follow the rename.
- Import status `validated` (mapping confirmed, nothing created); kind `contacts`.
The backfill runs with FORCE RLS off for these two tables inside the migration's transaction
(ADR 0073 §5), as the owner role cannot see tenant rows otherwise.
"""

from __future__ import annotations

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects import postgresql

revision: str = "0056"
down_revision: str | None = "0040"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None

UNFORCED = ("imports", "import_rows")

OLD_KINDS = "'parties', 'products'"
NEW_KINDS = "'parties', 'products', 'contacts'"
OLD_IMPORT_STATUSES = "'mapping_proposed', 'completed', 'failed'"
NEW_IMPORT_STATUSES = "'mapping_proposed', 'validated', 'completed', 'failed'"
OLD_ROW_STATUSES = "'pending', 'created', 'duplicate', 'error', 'skipped'"
NEW_ROW_STATUSES = "'pending', 'valid', 'invalid', 'duplicate', 'created', 'skipped'"


def _check(table: str, column: str, values: str) -> None:
    name = op.f(f"ck_{table}_{column}_valid")
    op.drop_constraint(name, table, type_="check")
    op.create_check_constraint(name, table, f"{column} IN ({values})")


def upgrade() -> None:
    for table in UNFORCED:
        op.execute(f"ALTER TABLE {table} NO FORCE ROW LEVEL SECURITY")

    op.add_column(
        "import_rows",
        sa.Column("version", sa.Integer(), server_default=sa.text("1"), nullable=False),
    )
    op.add_column(
        "import_rows",
        sa.Column(
            "edits",
            postgresql.JSONB(astext_type=sa.Text()),
            server_default=sa.text("'{}'::jsonb"),
            nullable=False,
        ),
    )
    op.add_column("import_rows", sa.Column("parent_id", sa.Uuid(), nullable=True))
    op.alter_column("import_rows", "version", server_default=None)
    op.alter_column("import_rows", "edits", server_default=None)

    op.drop_constraint(op.f("ck_import_rows_status_valid"), "import_rows", type_="check")
    op.execute("UPDATE import_rows SET status = 'invalid' WHERE status = 'error'")
    op.create_check_constraint(
        op.f("ck_import_rows_status_valid"), "import_rows", f"status IN ({NEW_ROW_STATUSES})"
    )
    # Plain-text errors (ADR 0037) become objects with a generic code.
    op.execute(
        """
        UPDATE import_rows SET errors = (
            SELECT coalesce(
                jsonb_agg(jsonb_build_object('field', NULL, 'code', 'invalid', 'message', e)),
                '[]'::jsonb
            )
            FROM jsonb_array_elements_text(errors) AS e
        )
        WHERE jsonb_typeof(errors) = 'array'
          AND jsonb_array_length(errors) > 0
          AND jsonb_typeof(errors -> 0) = 'string'
        """
    )
    op.execute(
        """
        UPDATE imports
        SET summary = (summary - 'error') || jsonb_build_object('invalid', summary -> 'error')
        WHERE summary ? 'error'
        """
    )
    _check("imports", "kind", NEW_KINDS)
    _check("imports", "status", NEW_IMPORT_STATUSES)

    for table in UNFORCED:
        op.execute(f"ALTER TABLE {table} FORCE ROW LEVEL SECURITY")


def downgrade() -> None:
    for table in UNFORCED:
        op.execute(f"ALTER TABLE {table} NO FORCE ROW LEVEL SECURITY")

    # Contacts imports have no place in the old schema (the contacts they created stay).
    op.execute("DELETE FROM imports WHERE kind = 'contacts'")
    op.execute("UPDATE imports SET status = 'mapping_proposed' WHERE status = 'validated'")
    _check("imports", "kind", OLD_KINDS)
    _check("imports", "status", OLD_IMPORT_STATUSES)
    op.execute(
        """
        UPDATE imports
        SET summary = (summary - 'invalid' - 'valid' - 'pending')
            || jsonb_build_object('error', coalesce(summary -> 'invalid', '0'::jsonb))
        WHERE summary ? 'invalid'
        """
    )

    op.drop_constraint(op.f("ck_import_rows_status_valid"), "import_rows", type_="check")
    op.execute(
        """
        UPDATE import_rows SET status = CASE status
            WHEN 'invalid' THEN 'error'
            WHEN 'valid' THEN 'pending'
            ELSE status
        END
        WHERE status IN ('invalid', 'valid')
        """
    )
    op.create_check_constraint(
        op.f("ck_import_rows_status_valid"), "import_rows", f"status IN ({OLD_ROW_STATUSES})"
    )
    op.execute(
        """
        UPDATE import_rows SET errors = (
            SELECT coalesce(jsonb_agg(e -> 'message'), '[]'::jsonb)
            FROM jsonb_array_elements(errors) AS e
        )
        WHERE jsonb_typeof(errors) = 'array'
          AND jsonb_array_length(errors) > 0
          AND jsonb_typeof(errors -> 0) = 'object'
        """
    )
    op.drop_column("import_rows", "parent_id")
    op.drop_column("import_rows", "edits")
    op.drop_column("import_rows", "version")

    for table in UNFORCED:
        op.execute(f"ALTER TABLE {table} FORCE ROW LEVEL SECURITY")
