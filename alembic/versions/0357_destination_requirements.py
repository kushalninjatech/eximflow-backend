"""destination requirements: reference, registration and statement rule kinds

Revision ID: 0357
Revises: 0350
Create Date: 2026-12-03

ADR 0285 (#128). Written by hand. No new tables: both tables keep their forced row-level security.

`doc_requirement_rules` gains the kind of a rule and the fields of each kind:
`requirement_kind varchar(16) NOT NULL DEFAULT 'document'`, `reference_label`,
`reference_pattern`, `registration_type`, `statement_text` (text), `statement_documents jsonb
NOT NULL DEFAULT '[]'`, `blocks_stage varchar(16)`, `effective_from` / `effective_to` (date),
`fact_status varchar(16)` and `fact_verify` (text). `document_type_code` becomes nullable: only
document rules need it (`ck_doc_requirement_rules_document_has_type`). Existing rules take the
defaults, so every rule that exists stays a document rule, unchanged. Adding columns with a default
and dropping NOT NULL fire no row triggers, so published versions (frozen by migration 0014) are
untouched.

`shipment_doc_requirements` gains the same kind fields (copied from the leading rule when the
requirements are recomputed) plus what a person records: `reference_value` (text) and
`reference_recorded_at`. Existing rows are documents.

Downgrade (forced RLS lifted for its two data updates, as in 0064): requirement rows of the other
kinds stop being required (kept as history, their key is
their derived code), rules of the other kinds are switched off and take their derived code as
document type (the frozen-version trigger is suspended for that one update), then NOT NULL comes
back and the columns go.

The reserved parent in the ticket was "0075"; the chain on `dev` now ends at 0439, so this revises
that (one head on the branch).
"""

from __future__ import annotations

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects import postgresql

revision: str = "0357"
down_revision: str | None = "0350"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None

RULES = "doc_requirement_rules"
ROWS = "shipment_doc_requirements"
# Frozen value sets (a later value needs its own migration).
KINDS = ("document", "reference", "registration", "statement")
STAGES = ("planning", "booking", "docs", "customs", "at_sea", "arrived", "payment")
FACT_STATUSES = ("verified", "to_verify")


def _in(values: Sequence[str]) -> str:
    return ", ".join(f"'{v}'" for v in values)


def _kind_columns() -> list[sa.Column[object]]:
    """The columns both tables gain."""
    return [
        sa.Column(
            "requirement_kind",
            sa.String(length=16),
            server_default=sa.text("'document'"),
            nullable=False,
        ),
        sa.Column("reference_label", sa.Text(), nullable=True),
        sa.Column("reference_pattern", sa.Text(), nullable=True),
        sa.Column("registration_type", sa.Text(), nullable=True),
        sa.Column("statement_text", sa.Text(), nullable=True),
        sa.Column(
            "statement_documents",
            postgresql.JSONB(astext_type=sa.Text()),
            server_default=sa.text("'[]'::jsonb"),
            nullable=False,
        ),
        sa.Column("blocks_stage", sa.String(length=16), nullable=True),
        sa.Column("fact_status", sa.String(length=16), nullable=True),
        sa.Column("fact_verify", sa.Text(), nullable=True),
    ]


def _checks(table: str) -> dict[str, str]:
    return {
        f"ck_{table}_requirement_kind_valid": f"requirement_kind IN ({_in(KINDS)})",
        f"ck_{table}_blocks_stage_valid": f"blocks_stage IS NULL OR blocks_stage IN ({_in(STAGES)})",
        f"ck_{table}_fact_status_valid": (
            f"fact_status IS NULL OR fact_status IN ({_in(FACT_STATUSES)})"
        ),
        f"ck_{table}_statement_documents_array": "jsonb_typeof(statement_documents) = 'array'",
    }


def upgrade() -> None:
    for column in _kind_columns():
        op.add_column(RULES, column)
    op.add_column(RULES, sa.Column("effective_from", sa.Date(), nullable=True))
    op.add_column(RULES, sa.Column("effective_to", sa.Date(), nullable=True))
    op.alter_column(RULES, "document_type_code", existing_type=sa.String(32), nullable=True)
    for name, expr in _checks(RULES).items():
        op.create_check_constraint(op.f(name), RULES, expr)
    op.create_check_constraint(
        op.f(f"ck_{RULES}_document_has_type"),
        RULES,
        "requirement_kind <> 'document' OR document_type_code IS NOT NULL",
    )

    for column in _kind_columns():
        op.add_column(ROWS, column)
    op.add_column(ROWS, sa.Column("reference_value", sa.Text(), nullable=True))
    op.add_column(
        ROWS, sa.Column("reference_recorded_at", sa.DateTime(timezone=True), nullable=True)
    )
    for name, expr in _checks(ROWS).items():
        op.create_check_constraint(op.f(name), ROWS, expr)


# The code a rule of another kind becomes a row under (`RuleSpec.row_code`), in SQL.
_DERIVED_CODE = """
left(regexp_replace(upper(
  CASE requirement_kind
    WHEN 'reference' THEN 'REF_' || coalesce(reference_label, '')
    WHEN 'registration' THEN 'REG_' || coalesce(registration_type, '')
    ELSE 'STMT_' || rule_key
  END), '[^A-Z0-9]', '_', 'g'), 32)
"""


def downgrade() -> None:
    # Forced RLS hides every row from the owner: lift it for the data updates (as 0064 does).
    op.execute(f"ALTER TABLE {ROWS} NO FORCE ROW LEVEL SECURITY")
    op.execute(
        f"UPDATE {ROWS} SET is_required = false WHERE requirement_kind <> 'document'"
        " AND is_required"
    )
    op.execute(f"ALTER TABLE {ROWS} FORCE ROW LEVEL SECURITY")
    for name in _checks(ROWS):
        op.drop_constraint(op.f(name), ROWS, type_="check")
    op.drop_column(ROWS, "reference_recorded_at")
    op.drop_column(ROWS, "reference_value")
    for column in reversed(_kind_columns()):
        op.drop_column(ROWS, column.name)

    op.execute(f"ALTER TABLE {RULES} NO FORCE ROW LEVEL SECURITY")
    op.execute(f"ALTER TABLE {RULES} DISABLE TRIGGER doc_requirement_rules_frozen")
    op.execute(
        f"UPDATE {RULES} SET document_type_code = {_DERIVED_CODE}, is_active = false"
        " WHERE document_type_code IS NULL"
    )
    op.execute(f"ALTER TABLE {RULES} ENABLE TRIGGER doc_requirement_rules_frozen")
    op.execute(f"ALTER TABLE {RULES} FORCE ROW LEVEL SECURITY")
    op.drop_constraint(op.f(f"ck_{RULES}_document_has_type"), RULES, type_="check")
    for name in _checks(RULES):
        op.drop_constraint(op.f(name), RULES, type_="check")
    op.alter_column(RULES, "document_type_code", existing_type=sa.String(32), nullable=False)
    op.drop_column(RULES, "effective_to")
    op.drop_column(RULES, "effective_from")
    for column in reversed(_kind_columns()):
        op.drop_column(RULES, column.name)
