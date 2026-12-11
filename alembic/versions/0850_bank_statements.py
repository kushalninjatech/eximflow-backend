"""bank statements as records: bank_statements, bank_statement_lines, the BANK_STATEMENT type

Revision ID: 0850
Revises: 0849
Create Date: 2026-12-11

Written by hand (#258, ADR 0374; the ticket reserved 0462, the orchestrator re-chains).

- `bank_statements` (tenant, forced RLS): one row per uploaded file (CSV, MT940, CAMT.053), its
  period, balances, line counts and status (`open`, `reconciled`, `unresolved_account`). One
  statement per file content in a workspace (`file_sha256`). `document_id` points at the stored
  file (`ON DELETE SET NULL`); `bank_account_id` at the company account the file's IBAN or
  account number resolved to (`ON DELETE SET NULL`).
- `bank_statement_lines` (tenant, forced RLS): every line of the file with its direction, match
  status and, when matched, the receipt (credit) or outgoing payment (debit) it is matched to.
  One outgoing payment matches at most one line (partial unique index).
- Document type `BANK_STATEMENT` ("Bank statement"): the uploaded file, stored once. Not a
  compose template (`we_generate = false`), so the generated-document CHECK lists (see 0441) are
  not extended.

Reversible: the downgrade drops both tables, retypes every tenant's `BANK_STATEMENT` documents to
`OTHER` (as 0613 and 0585 do: the files stay), then removes exactly the type row.
"""

from __future__ import annotations

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

from app.db.rls import tenant_rls_sql

revision: str = "0850"
down_revision: str | None = "0849"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None

STATEMENTS = "bank_statements"
LINES = "bank_statement_lines"
DOC_TYPE = "BANK_STATEMENT"
STATUSES = ("open", "reconciled", "unresolved_account")
DIRECTIONS = ("credit", "debit")
MATCH_STATUSES = ("unmatched", "matched", "ignored")
MATCHED_TYPES = ("payment", "outgoing_payment")

BANK_STATEMENT_TYPE = """
INSERT INTO document_types
  (code, name, category, default_issuer_role, we_generate, directions, expected_fields,
   pack_code, description, sort_order, is_active)
VALUES
  ('BANK_STATEMENT', 'Bank statement', 'financial', NULL, false,
   ARRAY['export', 'import']::varchar[],
   ARRAY['document.date']::varchar[],
   '_global',
   'The statement file a bank sent for one of the company''s accounts (CSV, MT940 or CAMT.053), '
   'kept as the record of the statement''s lines.',
   365, true)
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


def _common() -> list[sa.Column[object]]:
    return [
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
    ]


def upgrade() -> None:
    op.execute(BANK_STATEMENT_TYPE)
    op.create_table(
        STATEMENTS,
        *_common(),
        sa.Column("version", sa.Integer(), server_default="1", nullable=False),
        sa.Column("ref", sa.String(length=64), nullable=False),
        sa.Column("bank_account_id", sa.Uuid(), nullable=True),
        sa.Column("account_identifier", sa.String(length=64), nullable=True),
        sa.Column("format", sa.String(length=16), nullable=False),
        sa.Column("period_from", sa.Date(), nullable=True),
        sa.Column("period_to", sa.Date(), nullable=True),
        sa.Column("opening_balance", sa.Numeric(18, 4), nullable=True),
        sa.Column("closing_balance", sa.Numeric(18, 4), nullable=True),
        sa.Column("currency", sa.String(length=3), nullable=False),
        sa.Column("document_id", sa.Uuid(), nullable=True),
        sa.Column("file_sha256", sa.String(length=64), nullable=False),
        sa.Column("line_count", sa.Integer(), server_default="0", nullable=False),
        sa.Column("credit_count", sa.Integer(), server_default="0", nullable=False),
        sa.Column("debit_count", sa.Integer(), server_default="0", nullable=False),
        sa.Column("status", sa.String(length=24), server_default="open", nullable=False),
        sa.CheckConstraint(
            f"status IN ({_in(STATUSES)})", name=op.f(f"ck_{STATEMENTS}_status_valid")
        ),
        sa.CheckConstraint(
            "currency ~ '^[A-Z]{3}$'", name=op.f(f"ck_{STATEMENTS}_currency_format")
        ),
        sa.CheckConstraint(
            "file_sha256 ~ '^[0-9a-f]{64}$'", name=op.f(f"ck_{STATEMENTS}_sha256_format")
        ),
        sa.CheckConstraint(
            "line_count >= 0 AND credit_count >= 0 AND debit_count >= 0"
            " AND credit_count + debit_count = line_count",
            name=op.f(f"ck_{STATEMENTS}_counts_consistent"),
        ),
        sa.CheckConstraint(
            "period_to IS NULL OR period_from IS NULL OR period_to >= period_from",
            name=op.f(f"ck_{STATEMENTS}_period_order"),
        ),
        sa.ForeignKeyConstraint(
            ["bank_account_id"],
            ["company_bank_accounts.id"],
            name=op.f(f"fk_{STATEMENTS}_bank_account_id_company_bank_accounts"),
            ondelete="SET NULL",
        ),
        sa.ForeignKeyConstraint(
            ["document_id"],
            ["documents.id"],
            name=op.f(f"fk_{STATEMENTS}_document_id_documents"),
            ondelete="SET NULL",
        ),
        sa.PrimaryKeyConstraint("id", name=op.f(f"pk_{STATEMENTS}")),
    )
    op.create_index(op.f(f"ix_{STATEMENTS}_tenant_id"), STATEMENTS, ["tenant_id"])
    op.create_index("uq_bank_statements_tenant_ref", STATEMENTS, ["tenant_id", "ref"], unique=True)
    op.create_index(
        "uq_bank_statements_tenant_sha", STATEMENTS, ["tenant_id", "file_sha256"], unique=True
    )
    op.create_index(
        "ix_bank_statements_account", STATEMENTS, ["tenant_id", "bank_account_id", "status"]
    )
    op.create_index(
        "ix_bank_statements_recent", STATEMENTS, ["tenant_id", sa.text("created_at DESC"), "id"]
    )
    for statement in tenant_rls_sql(STATEMENTS):
        op.execute(statement)

    op.create_table(
        LINES,
        *_common(),
        sa.Column("statement_id", sa.Uuid(), nullable=False),
        sa.Column("line_no", sa.Integer(), nullable=False),
        sa.Column("direction", sa.String(length=8), nullable=False),
        sa.Column("amount", sa.Numeric(18, 4), nullable=False),
        sa.Column("currency", sa.String(length=3), nullable=False),
        sa.Column("value_date", sa.Date(), nullable=False),
        sa.Column("booking_date", sa.Date(), nullable=True),
        sa.Column("counterparty", sa.String(length=200), nullable=True),
        sa.Column("end_to_end_ref", sa.String(length=120), nullable=True),
        sa.Column("bank_ref", sa.String(length=120), nullable=True),
        sa.Column("remittance", sa.Text(), nullable=True),
        sa.Column("match_status", sa.String(length=16), server_default="unmatched", nullable=False),
        sa.Column("matched_type", sa.String(length=24), nullable=True),
        sa.Column("matched_id", sa.Uuid(), nullable=True),
        sa.Column("ignore_reason", sa.String(length=500), nullable=True),
        sa.Column("matched_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("matched_by", sa.Uuid(), nullable=True),
        sa.Column("dedupe_key", sa.String(length=64), nullable=False),
        sa.CheckConstraint(
            f"direction IN ({_in(DIRECTIONS)})", name=op.f(f"ck_{LINES}_direction_valid")
        ),
        sa.CheckConstraint(
            f"match_status IN ({_in(MATCH_STATUSES)})",
            name=op.f(f"ck_{LINES}_match_status_valid"),
        ),
        sa.CheckConstraint(
            f"matched_type IS NULL OR matched_type IN ({_in(MATCHED_TYPES)})",
            name=op.f(f"ck_{LINES}_matched_type_valid"),
        ),
        sa.CheckConstraint("currency ~ '^[A-Z]{3}$'", name=op.f(f"ck_{LINES}_currency_format")),
        sa.CheckConstraint("amount > 0", name=op.f(f"ck_{LINES}_amount_positive")),
        sa.CheckConstraint(
            "(match_status = 'matched') = (matched_type IS NOT NULL AND matched_id IS NOT NULL)",
            name=op.f(f"ck_{LINES}_matched_target"),
        ),
        sa.CheckConstraint(
            "match_status <> 'ignored' OR ignore_reason IS NOT NULL",
            name=op.f(f"ck_{LINES}_ignore_reason"),
        ),
        sa.ForeignKeyConstraint(
            ["statement_id"],
            [f"{STATEMENTS}.id"],
            name=op.f(f"fk_{LINES}_statement_id_{STATEMENTS}"),
            ondelete="RESTRICT",
        ),
        sa.PrimaryKeyConstraint("id", name=op.f(f"pk_{LINES}")),
    )
    op.create_index(op.f(f"ix_{LINES}_tenant_id"), LINES, ["tenant_id"])
    op.create_index(
        "ix_bank_statement_lines_statement", LINES, ["tenant_id", "statement_id", "line_no"]
    )
    op.create_index(
        "uq_bank_statement_lines_outgoing",
        LINES,
        ["tenant_id", "matched_id"],
        unique=True,
        postgresql_where=sa.text("match_status = 'matched' AND matched_type = 'outgoing_payment'"),
    )
    op.create_index(
        "ix_bank_statement_lines_matched", LINES, ["tenant_id", "matched_type", "matched_id"]
    )
    op.create_index(
        "uq_bank_statement_lines_dedupe", LINES, ["tenant_id", "dedupe_key"], unique=True
    )
    for statement in tenant_rls_sql(LINES):
        op.execute(statement)


def downgrade() -> None:
    # Lines first: they point at statements (dropping a table drops its keys, indexes, grants and
    # policy with it).
    op.drop_table(LINES)
    op.drop_table(STATEMENTS)
    # Deliberate, as in 0613: stored statement files become `OTHER` documents (deleting them would
    # lose customer files).
    _unforced(
        "documents",
        f"UPDATE documents SET document_type_code = 'OTHER' WHERE document_type_code = '{DOC_TYPE}'",
    )
    op.execute(f"DELETE FROM document_types WHERE code = '{DOC_TYPE}'")
