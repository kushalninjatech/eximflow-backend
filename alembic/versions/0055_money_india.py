"""money and India post-shipment: invoice drafts and notes, allocation undo, FX rate edits, IRMs,
realisation certificates (e-BRC), workspace country packs

Revision ID: 0055
Revises: 0051
Create Date: 2026-12-01

Written by hand (ADR 0102-0105).

- `invoices`: `ref` is null while a draft; `credited_amount`, `debited_amount` (credit and debit
  notes), `finalized_at` (backfilled from `created_at`); statuses `draft` and `credited`; the
  balance CHECKs include the notes.
- New tenant tables (forced RLS): `invoice_notes`, `inward_remittances`,
  `inward_remittance_allocations`, `realisation_certificates`, `workspace_country_packs`.
- `payment_allocations`: reversal (who, when, why). `realisation_records`: status `cancelled`,
  `certificate_id`. `fx_rates`: `version`, `archived_at`; the pair/day/source unique index covers
  live rates only.
- `realisation_records`, `incentive_claims` and IRM mappings link the export declaration in
  `customs_declarations` (0054) when it is recorded there.
- Record subjects gain `invoice_note`, `inward_remittance`, `realisation_certificate` on comments,
  file links, interactions, outbound messages and message templates. The subject CHECKs are read
  and extended (not rewritten from a fixed list), so this migration composes with others that add
  subjects whatever order they are chained in; the downgrade removes only these three.

FORCE ROW LEVEL SECURITY hides rows even from the owner, so the backfills lift it for their
statement inside this migration's transaction and put it back.
"""

from __future__ import annotations

import re
from collections.abc import Sequence
from typing import Any

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects import postgresql

from app.db.rls import tenant_rls_sql

revision: str = "0055"
down_revision: str | None = "0051"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None

NEW_TABLES = (
    "invoice_notes",
    "inward_remittances",
    "inward_remittance_allocations",
    "realisation_certificates",
    "workspace_country_packs",
)
# Money records that name the export declaration in customs (migration 0054's table).
DECLARATION_LINKED = ("realisation_records", "incentive_claims")
NEW_SUBJECTS = ("invoice_note", "inward_remittance", "realisation_certificate")
SUBJECT_TABLES = ("comments", "file_links", "interactions", "outbound_messages")
# Tables whose subject is optional (migration 0053's message templates).
NULLABLE_SUBJECT_TABLES = ("message_templates",)

INVOICE_STATUSES = "'draft', 'open', 'partially_paid', 'paid', 'credited', 'cancelled'"
OLD_INVOICE_STATUSES = "'open', 'partially_paid', 'paid', 'cancelled'"
NEW_BALANCE = (
    "outstanding_amount = total_amount + debited_amount - credited_amount - settled_amount"
)
NEW_SETTLED = (
    "settled_amount >= 0 AND credited_amount >= 0 AND debited_amount >= 0"
    " AND settled_amount + credited_amount <= total_amount + debited_amount"
)
NEW_PAID = (
    "(status IN ('paid', 'credited'))"
    " = (outstanding_amount = 0 AND status NOT IN ('cancelled', 'draft'))"
)
OLD_BALANCE = "outstanding_amount = total_amount - settled_amount"
OLD_SETTLED = "settled_amount >= 0 AND settled_amount <= total_amount"
OLD_PAID = "(status = 'paid') = (outstanding_amount = 0 AND status <> 'cancelled')"


def _audit_columns() -> list[sa.Column[Any]]:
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


def _unforced(table: str, *statements: str) -> None:
    op.execute(f"ALTER TABLE {table} NO FORCE ROW LEVEL SECURITY")
    for statement in statements:
        op.execute(statement)
    op.execute(f"ALTER TABLE {table} FORCE ROW LEVEL SECURITY")


def _replace_check(table: str, name: str, expression: str) -> None:
    op.drop_constraint(op.f(f"ck_{table}_{name}"), table, type_="check")
    op.create_check_constraint(op.f(f"ck_{table}_{name}"), table, expression)


def _subjects(table: str) -> list[str]:
    """The values the table's subject CHECK allows today, read from the catalog."""
    definition = (
        op.get_bind()
        .execute(
            sa.text(
                "SELECT pg_get_constraintdef(c.oid) FROM pg_constraint c"
                " WHERE c.conrelid = CAST(:table AS regclass) AND c.conname = :name"
            ),
            {"table": table, "name": f"ck_{table}_subject_type_valid"},
        )
        .scalar_one()
    )
    return list(dict.fromkeys(re.findall(r"'([a-z_]+)'", str(definition))))


def _set_subjects(table: str, values: Sequence[str]) -> None:
    name = f"ck_{table}_subject_type_valid"
    listed = ", ".join(f"'{v}'" for v in values)
    expr = f"subject_type IN ({listed})"
    if table in NULLABLE_SUBJECT_TABLES:
        expr = f"subject_type IS NULL OR {expr}"
    op.execute(f"ALTER TABLE {table} DROP CONSTRAINT {name}")
    op.execute(f"ALTER TABLE {table} ADD CONSTRAINT {name} CHECK ({expr})")


def upgrade() -> None:
    # ---------------------------------------------------------------- invoices
    op.alter_column("invoices", "ref", existing_type=sa.String(length=64), nullable=True)
    op.add_column(
        "invoices",
        sa.Column(
            "credited_amount", sa.Numeric(precision=18, scale=4), server_default="0", nullable=False
        ),
    )
    op.add_column(
        "invoices",
        sa.Column(
            "debited_amount", sa.Numeric(precision=18, scale=4), server_default="0", nullable=False
        ),
    )
    op.add_column("invoices", sa.Column("finalized_at", sa.DateTime(timezone=True), nullable=True))
    _unforced("invoices", "UPDATE invoices SET finalized_at = created_at")
    _replace_check("invoices", "status_valid", f"status IN ({INVOICE_STATUSES})")
    _replace_check("invoices", "settled_range", NEW_SETTLED)
    _replace_check("invoices", "outstanding_is_balance", NEW_BALANCE)
    _replace_check("invoices", "paid_when_settled", NEW_PAID)
    op.create_check_constraint(
        op.f("ck_invoices_credited_unpaid"),
        "invoices",
        "status <> 'credited' OR settled_amount = 0",
    )
    op.create_check_constraint(
        op.f("ck_invoices_ref_when_issued"),
        "invoices",
        "status IN ('draft', 'cancelled') OR ref IS NOT NULL",
    )

    op.create_table(
        "invoice_notes",
        sa.Column("invoice_id", sa.Uuid(), nullable=False),
        sa.Column("kind", sa.String(length=8), nullable=False),
        sa.Column("ref", sa.String(length=64), nullable=False),
        sa.Column("status", sa.String(length=16), nullable=False),
        sa.Column("note_date", sa.Date(), nullable=False),
        sa.Column("currency", sa.String(length=3), nullable=False),
        sa.Column("amount", sa.Numeric(precision=18, scale=4), nullable=False),
        sa.Column("tax_amount", sa.Numeric(precision=18, scale=4), nullable=True),
        sa.Column("reason", sa.String(length=500), nullable=False),
        sa.Column("cancel_reason", sa.String(length=500), nullable=True),
        sa.Column("cancelled_at", sa.DateTime(timezone=True), nullable=True),
        *_audit_columns(),
        sa.Column("version", sa.Integer(), nullable=False),
        sa.CheckConstraint("kind IN ('credit', 'debit')", name=op.f("ck_invoice_notes_kind_valid")),
        sa.CheckConstraint(
            "status IN ('issued', 'cancelled')", name=op.f("ck_invoice_notes_status_valid")
        ),
        sa.CheckConstraint(
            "currency ~ '^[A-Z]{3}$'", name=op.f("ck_invoice_notes_currency_format")
        ),
        sa.CheckConstraint("amount > 0", name=op.f("ck_invoice_notes_amount_positive")),
        sa.CheckConstraint(
            "tax_amount IS NULL OR (tax_amount >= 0 AND tax_amount <= amount)",
            name=op.f("ck_invoice_notes_tax_range"),
        ),
        sa.CheckConstraint(
            "status <> 'cancelled' OR cancel_reason IS NOT NULL",
            name=op.f("ck_invoice_notes_cancel_reason"),
        ),
        sa.ForeignKeyConstraint(
            ["invoice_id"],
            ["invoices.id"],
            name=op.f("fk_invoice_notes_invoice_id_invoices"),
            ondelete="RESTRICT",
        ),
        sa.PrimaryKeyConstraint("id", name=op.f("pk_invoice_notes")),
    )
    op.create_index(op.f("ix_invoice_notes_invoice_id"), "invoice_notes", ["invoice_id"])
    op.create_index(op.f("ix_invoice_notes_tenant_id"), "invoice_notes", ["tenant_id"])
    op.create_index(
        "uq_invoice_notes_tenant_ref", "invoice_notes", ["tenant_id", "ref"], unique=True
    )

    # ---------------------------------------------------------------- allocations, FX rates
    op.add_column(
        "payment_allocations",
        sa.Column("reversed_at", sa.DateTime(timezone=True), nullable=True),
    )
    op.add_column("payment_allocations", sa.Column("reversed_by", sa.Uuid(), nullable=True))
    op.add_column(
        "payment_allocations", sa.Column("reversal_reason", sa.String(length=500), nullable=True)
    )
    op.create_check_constraint(
        op.f("ck_payment_allocations_reversal_reason_reversed"),
        "payment_allocations",
        "reversed_at IS NOT NULL OR reversal_reason IS NULL",
    )

    op.add_column(
        "fx_rates", sa.Column("version", sa.Integer(), server_default="1", nullable=False)
    )
    op.add_column("fx_rates", sa.Column("archived_at", sa.DateTime(timezone=True), nullable=True))
    op.drop_index("uq_fx_rates_tenant_pair_date_source", table_name="fx_rates")
    op.create_index(
        "uq_fx_rates_tenant_pair_date_source",
        "fx_rates",
        ["tenant_id", "base", "quote", "rate_date", "source"],
        unique=True,
        postgresql_where=sa.text("archived_at IS NULL"),
    )

    # ---------------------------------------------------------------- remittances (IRM)
    op.create_table(
        "inward_remittances",
        sa.Column("pack_code", sa.String(length=8), nullable=False),
        sa.Column("reference", sa.String(length=64), nullable=False),
        sa.Column("issue_date", sa.Date(), nullable=True),
        sa.Column("remittance_date", sa.Date(), nullable=False),
        sa.Column("currency", sa.String(length=3), nullable=False),
        sa.Column("amount", sa.Numeric(precision=18, scale=4), nullable=False),
        sa.Column("allocated_amount", sa.Numeric(precision=18, scale=4), nullable=False),
        sa.Column("status", sa.String(length=24), nullable=False),
        sa.Column("purpose_code", sa.String(length=16), nullable=True),
        sa.Column("remitter_name", sa.String(length=300), nullable=True),
        sa.Column("remitter_country", sa.String(length=2), nullable=True),
        sa.Column("bank_code", sa.String(length=20), nullable=True),
        sa.Column("branch_code", sa.String(length=20), nullable=True),
        sa.Column("payment_id", sa.Uuid(), nullable=True),
        sa.Column("customer_id", sa.Uuid(), nullable=True),
        sa.Column("notes", sa.Text(), nullable=True),
        *_audit_columns(),
        sa.Column("version", sa.Integer(), nullable=False),
        sa.CheckConstraint(
            "status IN ('unallocated', 'partially_allocated', 'allocated')",
            name=op.f("ck_inward_remittances_status_valid"),
        ),
        sa.CheckConstraint(
            "currency ~ '^[A-Z]{3}$'", name=op.f("ck_inward_remittances_currency_format")
        ),
        sa.CheckConstraint("amount > 0", name=op.f("ck_inward_remittances_amount_positive")),
        sa.CheckConstraint(
            "allocated_amount >= 0 AND allocated_amount <= amount",
            name=op.f("ck_inward_remittances_allocated_range"),
        ),
        sa.CheckConstraint(
            "remitter_country IS NULL OR remitter_country ~ '^[A-Z]{2}$'",
            name=op.f("ck_inward_remittances_remitter_country_format"),
        ),
        sa.ForeignKeyConstraint(
            ["payment_id"],
            ["payments_received.id"],
            name=op.f("fk_inward_remittances_payment_id_payments_received"),
            ondelete="RESTRICT",
        ),
        sa.ForeignKeyConstraint(
            ["customer_id"],
            ["parties.id"],
            name=op.f("fk_inward_remittances_customer_id_parties"),
            ondelete="RESTRICT",
        ),
        sa.PrimaryKeyConstraint("id", name=op.f("pk_inward_remittances")),
    )
    op.create_index(op.f("ix_inward_remittances_tenant_id"), "inward_remittances", ["tenant_id"])
    op.create_index(op.f("ix_inward_remittances_payment_id"), "inward_remittances", ["payment_id"])
    op.create_index(
        "uq_inward_remittances_tenant_reference",
        "inward_remittances",
        ["tenant_id", "reference"],
        unique=True,
    )
    op.create_index(
        "ix_inward_remittances_status",
        "inward_remittances",
        ["tenant_id", "status", "remittance_date"],
    )

    op.create_table(
        "inward_remittance_allocations",
        sa.Column("remittance_id", sa.Uuid(), nullable=False),
        sa.Column("invoice_id", sa.Uuid(), nullable=True),
        sa.Column("shipment_id", sa.Uuid(), nullable=True),
        sa.Column("customs_declaration_id", sa.Uuid(), nullable=True),
        sa.Column("declaration_ref", sa.String(length=64), nullable=True),
        sa.Column("declaration_date", sa.Date(), nullable=True),
        sa.Column("port_code", sa.String(length=16), nullable=True),
        sa.Column("amount", sa.Numeric(precision=18, scale=4), nullable=False),
        sa.Column("reversed_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("reversed_by", sa.Uuid(), nullable=True),
        sa.Column("reversal_reason", sa.String(length=500), nullable=True),
        *_audit_columns(),
        sa.CheckConstraint(
            "amount > 0", name=op.f("ck_inward_remittance_allocations_amount_positive")
        ),
        sa.CheckConstraint(
            "invoice_id IS NOT NULL OR declaration_ref IS NOT NULL",
            name=op.f("ck_inward_remittance_allocations_has_target"),
        ),
        sa.CheckConstraint(
            "declaration_ref IS NOT NULL OR (declaration_date IS NULL AND port_code IS NULL)",
            name=op.f("ck_inward_remittance_allocations_declaration_parts"),
        ),
        sa.CheckConstraint(
            "reversed_at IS NOT NULL OR reversal_reason IS NULL",
            name=op.f("ck_inward_remittance_allocations_reversal_reason_reversed"),
        ),
        sa.ForeignKeyConstraint(
            ["remittance_id"],
            ["inward_remittances.id"],
            name=op.f("fk_inward_remittance_allocations_remittance_id_inward_remittances"),
            ondelete="RESTRICT",
        ),
        sa.ForeignKeyConstraint(
            ["invoice_id"],
            ["invoices.id"],
            name=op.f("fk_inward_remittance_allocations_invoice_id_invoices"),
            ondelete="RESTRICT",
        ),
        sa.ForeignKeyConstraint(
            ["shipment_id"],
            ["shipments.id"],
            name=op.f("fk_inward_remittance_allocations_shipment_id_shipments"),
            ondelete="RESTRICT",
        ),
        sa.PrimaryKeyConstraint("id", name=op.f("pk_inward_remittance_allocations")),
    )
    op.create_index(
        op.f("ix_inward_remittance_allocations_tenant_id"),
        "inward_remittance_allocations",
        ["tenant_id"],
    )
    op.create_index(
        op.f("ix_inward_remittance_allocations_remittance_id"),
        "inward_remittance_allocations",
        ["remittance_id"],
    )
    op.create_index(
        op.f("ix_inward_remittance_allocations_invoice_id"),
        "inward_remittance_allocations",
        ["invoice_id"],
    )
    op.create_index(
        "ix_inward_remittance_allocations_declaration",
        "inward_remittance_allocations",
        ["tenant_id", "declaration_ref"],
    )

    # ---------------------------------------------------------------- certificates (e-BRC)
    op.create_table(
        "realisation_certificates",
        sa.Column("pack_code", sa.String(length=8), nullable=False),
        sa.Column("number", sa.String(length=64), nullable=False),
        sa.Column("issued_on", sa.Date(), nullable=False),
        sa.Column("status", sa.String(length=16), nullable=False),
        sa.Column("match_status", sa.String(length=16), nullable=False),
        sa.Column("match_note", sa.String(length=48), nullable=True),
        sa.Column("bill_ref", sa.String(length=64), nullable=True),
        sa.Column("declaration_ref", sa.String(length=64), nullable=True),
        sa.Column("declaration_date", sa.Date(), nullable=True),
        sa.Column("port_code", sa.String(length=16), nullable=True),
        sa.Column("currency", sa.String(length=3), nullable=False),
        sa.Column("realised_amount", sa.Numeric(precision=18, scale=4), nullable=False),
        sa.Column("realised_on", sa.Date(), nullable=False),
        sa.Column("utilisation", sa.String(length=24), nullable=True),
        sa.Column("source", sa.String(length=16), nullable=False),
        sa.Column("import_id", sa.Uuid(), nullable=True),
        sa.Column("raw", postgresql.JSONB(astext_type=sa.Text()), nullable=False),
        *_audit_columns(),
        sa.CheckConstraint(
            "status IN ('active', 'cancelled')",
            name=op.f("ck_realisation_certificates_status_valid"),
        ),
        sa.CheckConstraint(
            "match_status IN ('matched', 'unmatched', 'ambiguous', 'skipped')",
            name=op.f("ck_realisation_certificates_match_status_valid"),
        ),
        sa.CheckConstraint(
            "source IN ('import', 'manual')",
            name=op.f("ck_realisation_certificates_source_valid"),
        ),
        sa.CheckConstraint(
            "currency ~ '^[A-Z]{3}$'", name=op.f("ck_realisation_certificates_currency_format")
        ),
        sa.CheckConstraint(
            "realised_amount > 0", name=op.f("ck_realisation_certificates_realised_amount_positive")
        ),
        sa.PrimaryKeyConstraint("id", name=op.f("pk_realisation_certificates")),
    )
    op.create_index(
        op.f("ix_realisation_certificates_tenant_id"), "realisation_certificates", ["tenant_id"]
    )
    op.create_index(
        "uq_realisation_certificates_tenant_number",
        "realisation_certificates",
        ["tenant_id", "number"],
        unique=True,
    )
    op.create_index(
        "ix_realisation_certificates_match",
        "realisation_certificates",
        ["tenant_id", "match_status", "issued_on"],
    )

    _replace_check(
        "realisation_records", "status_valid", "status IN ('open', 'complete', 'cancelled')"
    )
    op.add_column("realisation_records", sa.Column("certificate_id", sa.Uuid(), nullable=True))
    op.create_foreign_key(
        op.f("fk_realisation_records_certificate_id_realisation_certificates"),
        "realisation_records",
        "realisation_certificates",
        ["certificate_id"],
        ["id"],
        ondelete="RESTRICT",
    )
    op.create_index(
        op.f("ix_realisation_records_certificate_id"), "realisation_records", ["certificate_id"]
    )

    # ---------------------------------------------------------------- links to customs (0054)
    op.create_foreign_key(
        op.f("fk_inward_remittance_allocations_customs_declaration_id_customs_declarations"),
        "inward_remittance_allocations",
        "customs_declarations",
        ["customs_declaration_id"],
        ["id"],
        ondelete="RESTRICT",
    )
    for table in DECLARATION_LINKED:
        op.add_column(table, sa.Column("customs_declaration_id", sa.Uuid(), nullable=True))
        op.create_foreign_key(
            op.f(f"fk_{table}_customs_declaration_id_customs_declarations"),
            table,
            "customs_declarations",
            ["customs_declaration_id"],
            ["id"],
            ondelete="RESTRICT",
        )
        op.create_index(
            op.f(f"ix_{table}_customs_declaration_id"), table, ["customs_declaration_id"]
        )

    # ---------------------------------------------------------------- workspace country packs
    op.create_table(
        "workspace_country_packs",
        sa.Column("pack_code", sa.String(length=8), nullable=False),
        *_audit_columns(),
        sa.CheckConstraint(
            "pack_code ~ '^[A-Z]{2}$'", name=op.f("ck_workspace_country_packs_pack_code_format")
        ),
        sa.PrimaryKeyConstraint("id", name=op.f("pk_workspace_country_packs")),
    )
    op.create_index(
        op.f("ix_workspace_country_packs_tenant_id"), "workspace_country_packs", ["tenant_id"]
    )
    op.create_index(
        "uq_workspace_country_packs_code",
        "workspace_country_packs",
        ["tenant_id", "pack_code"],
        unique=True,
    )

    for table in NEW_TABLES:
        for stmt in tenant_rls_sql(table):
            op.execute(stmt)

    for table in (*SUBJECT_TABLES, *NULLABLE_SUBJECT_TABLES):
        current = _subjects(table)
        _set_subjects(table, [*current, *(s for s in NEW_SUBJECTS if s not in current)])


def downgrade() -> None:
    subjects = ", ".join(f"'{s}'" for s in NEW_SUBJECTS)
    for table in (*SUBJECT_TABLES, *NULLABLE_SUBJECT_TABLES):
        _unforced(table, f"DELETE FROM {table} WHERE subject_type IN ({subjects})")
        _set_subjects(table, [s for s in _subjects(table) if s not in NEW_SUBJECTS])
    _unforced("tasks", f"DELETE FROM tasks WHERE record_type IN ({subjects})")

    for table in DECLARATION_LINKED:
        op.drop_index(op.f(f"ix_{table}_customs_declaration_id"), table_name=table)
        op.drop_constraint(
            op.f(f"fk_{table}_customs_declaration_id_customs_declarations"),
            table,
            type_="foreignkey",
        )
        op.drop_column(table, "customs_declaration_id")

    op.drop_index("uq_workspace_country_packs_code", table_name="workspace_country_packs")
    op.drop_index(
        op.f("ix_workspace_country_packs_tenant_id"), table_name="workspace_country_packs"
    )
    op.drop_table("workspace_country_packs")

    # Undone allocations and their cancelled realisation records can't be represented before
    # this revision; neither can certificates or the notes' effect on balances.
    _unforced(
        "realisation_records",
        "DELETE FROM realisation_records WHERE status = 'cancelled'",
        "UPDATE realisation_records SET certificate_id = NULL",
    )
    op.drop_index(op.f("ix_realisation_records_certificate_id"), table_name="realisation_records")
    op.drop_constraint(
        op.f("fk_realisation_records_certificate_id_realisation_certificates"),
        "realisation_records",
        type_="foreignkey",
    )
    op.drop_column("realisation_records", "certificate_id")
    _replace_check("realisation_records", "status_valid", "status IN ('open', 'complete')")

    op.drop_index("ix_realisation_certificates_match", table_name="realisation_certificates")
    op.drop_index(
        "uq_realisation_certificates_tenant_number", table_name="realisation_certificates"
    )
    op.drop_index(
        op.f("ix_realisation_certificates_tenant_id"), table_name="realisation_certificates"
    )
    op.drop_table("realisation_certificates")

    op.drop_index(
        "ix_inward_remittance_allocations_declaration",
        table_name="inward_remittance_allocations",
    )
    op.drop_index(
        op.f("ix_inward_remittance_allocations_invoice_id"),
        table_name="inward_remittance_allocations",
    )
    op.drop_index(
        op.f("ix_inward_remittance_allocations_remittance_id"),
        table_name="inward_remittance_allocations",
    )
    op.drop_index(
        op.f("ix_inward_remittance_allocations_tenant_id"),
        table_name="inward_remittance_allocations",
    )
    op.drop_table("inward_remittance_allocations")
    op.drop_index("ix_inward_remittances_status", table_name="inward_remittances")
    op.drop_index("uq_inward_remittances_tenant_reference", table_name="inward_remittances")
    op.drop_index(op.f("ix_inward_remittances_payment_id"), table_name="inward_remittances")
    op.drop_index(op.f("ix_inward_remittances_tenant_id"), table_name="inward_remittances")
    op.drop_table("inward_remittances")

    _unforced(
        "fx_rates",
        # Archived rates that a live one replaced would collide with the full unique index.
        "DELETE FROM fx_rates a WHERE a.archived_at IS NOT NULL AND EXISTS ("
        " SELECT 1 FROM fx_rates b WHERE b.tenant_id = a.tenant_id AND b.base = a.base"
        " AND b.quote = a.quote AND b.rate_date = a.rate_date AND b.source = a.source"
        " AND b.id <> a.id AND (b.archived_at IS NULL OR b.id < a.id))",
    )
    op.drop_index("uq_fx_rates_tenant_pair_date_source", table_name="fx_rates")
    op.create_index(
        "uq_fx_rates_tenant_pair_date_source",
        "fx_rates",
        ["tenant_id", "base", "quote", "rate_date", "source"],
        unique=True,
    )
    op.drop_column("fx_rates", "archived_at")
    op.drop_column("fx_rates", "version")

    _unforced(
        "payment_allocations", "DELETE FROM payment_allocations WHERE reversed_at IS NOT NULL"
    )
    op.drop_constraint(
        op.f("ck_payment_allocations_reversal_reason_reversed"),
        "payment_allocations",
        type_="check",
    )
    op.drop_column("payment_allocations", "reversal_reason")
    op.drop_column("payment_allocations", "reversed_by")
    op.drop_column("payment_allocations", "reversed_at")

    op.drop_index("uq_invoice_notes_tenant_ref", table_name="invoice_notes")
    op.drop_index(op.f("ix_invoice_notes_tenant_id"), table_name="invoice_notes")
    op.drop_index(op.f("ix_invoice_notes_invoice_id"), table_name="invoice_notes")
    op.drop_table("invoice_notes")

    op.drop_constraint(op.f("ck_invoices_ref_when_issued"), "invoices", type_="check")
    op.drop_constraint(op.f("ck_invoices_credited_unpaid"), "invoices", type_="check")
    for name in ("status_valid", "settled_range", "outstanding_is_balance", "paid_when_settled"):
        op.drop_constraint(op.f(f"ck_invoices_{name}"), "invoices", type_="check")
    # Unnumbered invoices (drafts, cancelled drafts) had no place before this revision;
    # balances drop the notes' effect.
    _unforced(
        "incentive_claims",
        "UPDATE incentive_claims SET invoice_id = NULL WHERE invoice_id IN"
        " (SELECT id FROM invoices WHERE ref IS NULL)",
    )
    _unforced(
        "invoices",
        "DELETE FROM invoices WHERE ref IS NULL",
        "UPDATE invoices SET settled_amount = LEAST(settled_amount, total_amount)",
        "UPDATE invoices SET outstanding_amount = total_amount - settled_amount,"
        " status = CASE WHEN status = 'cancelled' THEN 'cancelled'"
        " WHEN settled_amount = 0 THEN 'open'"
        " WHEN settled_amount >= total_amount THEN 'paid'"
        " ELSE 'partially_paid' END",
    )
    op.create_check_constraint(
        op.f("ck_invoices_status_valid"), "invoices", f"status IN ({OLD_INVOICE_STATUSES})"
    )
    op.create_check_constraint(op.f("ck_invoices_settled_range"), "invoices", OLD_SETTLED)
    op.create_check_constraint(op.f("ck_invoices_outstanding_is_balance"), "invoices", OLD_BALANCE)
    op.create_check_constraint(op.f("ck_invoices_paid_when_settled"), "invoices", OLD_PAID)
    op.drop_column("invoices", "finalized_at")
    op.drop_column("invoices", "debited_amount")
    op.drop_column("invoices", "credited_amount")
    op.alter_column("invoices", "ref", existing_type=sa.String(length=64), nullable=False)
