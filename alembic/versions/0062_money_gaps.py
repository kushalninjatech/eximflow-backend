"""money gaps: advances against orders, payments out, the rate an invoice was booked at

Revision ID: 0062
Revises: 0120
Create Date: 2026-12-02

Written by hand (ADR 0121-0123).

- New tenant tables (forced RLS): `order_advances` (part of a receipt held for a sales order) and
  `outgoing_payments` (money paid out to suppliers, recorded, never made).
- `payment_allocations.advance_id`: an allocation drawn from an advance (an "application").
- `invoices.booked_fx_rate`, `booked_fx_rate_date`, `booked_fx_rate_source`, `booked_fx_rate_id`,
  `booked_base_currency`: the rate a foreign-currency invoice was booked at when issued.
- Record subjects gain `outgoing_payment` on comments, file links, interactions, outbound messages
  and message templates. The subject CHECKs are read from the catalog and extended, so this
  composes with other migrations that add subjects in either order; the downgrade removes only
  this value.

FORCE ROW LEVEL SECURITY hides rows even from the owner, so the downgrade's data fixes lift it for
their statements inside this migration's transaction and put it back.
"""

from __future__ import annotations

import re
from collections.abc import Sequence
from typing import Any

import sqlalchemy as sa
from alembic import op

from app.db.rls import tenant_rls_sql

revision: str = "0062"
down_revision: str | None = "0120"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None

NEW_TABLES = ("order_advances", "outgoing_payments")
NEW_SUBJECT = "outgoing_payment"
SUBJECT_TABLES = ("comments", "file_links", "interactions", "outbound_messages")
# Tables whose subject is optional (message templates).
NULLABLE_SUBJECT_TABLES = ("message_templates",)
MONEY = sa.Numeric(precision=18, scale=4)
RATE = sa.Numeric(precision=18, scale=8)


def _base_columns() -> list[sa.Column[Any]]:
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
        sa.Column("version", sa.Integer(), nullable=False),
    ]


def _unforced(table: str, *statements: str) -> None:
    op.execute(f"ALTER TABLE {table} NO FORCE ROW LEVEL SECURITY")
    for statement in statements:
        op.execute(statement)
    op.execute(f"ALTER TABLE {table} FORCE ROW LEVEL SECURITY")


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
    # ---------------------------------------------------------------- invoices: booked rate
    op.add_column("invoices", sa.Column("booked_fx_rate", RATE, nullable=True))
    op.add_column("invoices", sa.Column("booked_fx_rate_date", sa.Date(), nullable=True))
    op.add_column(
        "invoices", sa.Column("booked_fx_rate_source", sa.String(length=16), nullable=True)
    )
    op.add_column("invoices", sa.Column("booked_fx_rate_id", sa.Uuid(), nullable=True))
    op.add_column("invoices", sa.Column("booked_base_currency", sa.String(length=3), nullable=True))
    op.create_foreign_key(
        op.f("fk_invoices_booked_fx_rate_id_fx_rates"),
        "invoices",
        "fx_rates",
        ["booked_fx_rate_id"],
        ["id"],
        ondelete="SET NULL",
    )
    op.create_check_constraint(
        op.f("ck_invoices_booked_rate_complete"),
        "invoices",
        "(booked_fx_rate IS NULL) = (booked_fx_rate_date IS NULL)"
        " AND (booked_fx_rate IS NULL) = (booked_base_currency IS NULL)",
    )
    op.create_check_constraint(
        op.f("ck_invoices_booked_rate_positive"),
        "invoices",
        "booked_fx_rate IS NULL OR booked_fx_rate > 0",
    )
    op.create_check_constraint(
        op.f("ck_invoices_booked_base_currency_format"),
        "invoices",
        "booked_base_currency IS NULL OR booked_base_currency ~ '^[A-Z]{3}$'",
    )

    # ---------------------------------------------------------------- order advances
    op.create_table(
        "order_advances",
        sa.Column("payment_id", sa.Uuid(), nullable=False),
        sa.Column("sales_order_id", sa.Uuid(), nullable=False),
        sa.Column("customer_id", sa.Uuid(), nullable=False),
        sa.Column("proforma_invoice_id", sa.Uuid(), nullable=True),
        sa.Column("currency", sa.String(length=3), nullable=False),
        sa.Column("amount", MONEY, nullable=False),
        sa.Column("applied_amount", MONEY, nullable=False),
        sa.Column("received_on", sa.Date(), nullable=False),
        sa.Column("status", sa.String(length=24), nullable=False),
        sa.Column("released_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("released_by", sa.Uuid(), nullable=True),
        sa.Column("release_reason", sa.String(length=500), nullable=True),
        *_base_columns(),
        sa.CheckConstraint(
            "status IN ('held', 'partially_applied', 'applied', 'released')",
            name=op.f("ck_order_advances_status_valid"),
        ),
        sa.CheckConstraint(
            "currency ~ '^[A-Z]{3}$'", name=op.f("ck_order_advances_currency_format")
        ),
        sa.CheckConstraint("amount > 0", name=op.f("ck_order_advances_amount_positive")),
        sa.CheckConstraint(
            "applied_amount >= 0 AND applied_amount <= amount",
            name=op.f("ck_order_advances_applied_range"),
        ),
        sa.CheckConstraint(
            "(status = 'released' AND released_at IS NOT NULL AND applied_amount = 0)"
            " OR (status = 'held' AND released_at IS NULL AND applied_amount = 0)"
            " OR (status = 'partially_applied' AND released_at IS NULL"
            " AND applied_amount > 0 AND applied_amount < amount)"
            " OR (status = 'applied' AND released_at IS NULL AND applied_amount = amount)",
            name=op.f("ck_order_advances_status_matches_balance"),
        ),
        sa.CheckConstraint(
            "released_at IS NOT NULL OR release_reason IS NULL",
            name=op.f("ck_order_advances_release_reason_released"),
        ),
        sa.ForeignKeyConstraint(
            ["payment_id"],
            ["payments_received.id"],
            name=op.f("fk_order_advances_payment_id_payments_received"),
            ondelete="RESTRICT",
        ),
        sa.ForeignKeyConstraint(
            ["sales_order_id"],
            ["sales_orders.id"],
            name=op.f("fk_order_advances_sales_order_id_sales_orders"),
            ondelete="RESTRICT",
        ),
        sa.ForeignKeyConstraint(
            ["customer_id"],
            ["parties.id"],
            name=op.f("fk_order_advances_customer_id_parties"),
            ondelete="RESTRICT",
        ),
        sa.ForeignKeyConstraint(
            ["proforma_invoice_id"],
            ["invoices.id"],
            name=op.f("fk_order_advances_proforma_invoice_id_invoices"),
            ondelete="RESTRICT",
        ),
        sa.PrimaryKeyConstraint("id", name=op.f("pk_order_advances")),
    )
    op.create_index(op.f("ix_order_advances_tenant_id"), "order_advances", ["tenant_id"])
    op.create_index(op.f("ix_order_advances_payment_id"), "order_advances", ["payment_id"])
    op.create_index(
        op.f("ix_order_advances_proforma_invoice_id"), "order_advances", ["proforma_invoice_id"]
    )
    op.create_index(
        "ix_order_advances_order", "order_advances", ["tenant_id", "sales_order_id", "status"]
    )
    op.create_index(
        "ix_order_advances_customer", "order_advances", ["tenant_id", "customer_id", "status"]
    )

    op.add_column("payment_allocations", sa.Column("advance_id", sa.Uuid(), nullable=True))
    op.create_foreign_key(
        op.f("fk_payment_allocations_advance_id_order_advances"),
        "payment_allocations",
        "order_advances",
        ["advance_id"],
        ["id"],
        ondelete="RESTRICT",
    )
    op.create_index(
        op.f("ix_payment_allocations_advance_id"), "payment_allocations", ["advance_id"]
    )

    # ---------------------------------------------------------------- payments out
    op.create_table(
        "outgoing_payments",
        sa.Column("ref", sa.String(length=64), nullable=False),
        sa.Column("kind", sa.String(length=16), nullable=False),
        sa.Column("status", sa.String(length=16), nullable=False),
        sa.Column("payee_party_id", sa.Uuid(), nullable=False),
        sa.Column("purchase_order_id", sa.Uuid(), nullable=True),
        sa.Column("bill_reference", sa.String(length=100), nullable=True),
        sa.Column("amount", MONEY, nullable=False),
        sa.Column("currency", sa.String(length=3), nullable=False),
        sa.Column("payment_date", sa.Date(), nullable=False),
        sa.Column("method", sa.String(length=16), nullable=False),
        sa.Column("bank_reference", sa.String(length=120), nullable=True),
        sa.Column("bank_account_id", sa.Uuid(), nullable=True),
        sa.Column("bank_charges", MONEY, nullable=True),
        sa.Column("converted_amount", MONEY, nullable=True),
        sa.Column("converted_currency", sa.String(length=3), nullable=True),
        sa.Column("fx_rate", RATE, nullable=True),
        sa.Column("fx_rate_date", sa.Date(), nullable=True),
        sa.Column("notes", sa.Text(), nullable=True),
        sa.Column("recorded_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("recorded_by", sa.Uuid(), nullable=True),
        sa.Column("cancelled_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("cancel_reason", sa.String(length=500), nullable=True),
        *_base_columns(),
        sa.CheckConstraint(
            "kind IN ('advance', 'payment')", name=op.f("ck_outgoing_payments_kind_valid")
        ),
        sa.CheckConstraint(
            "status IN ('drafted', 'recorded', 'cancelled')",
            name=op.f("ck_outgoing_payments_status_valid"),
        ),
        sa.CheckConstraint(
            "method IN ('bank_transfer', 'cheque', 'card', 'cash', 'other')",
            name=op.f("ck_outgoing_payments_method_valid"),
        ),
        sa.CheckConstraint(
            "currency ~ '^[A-Z]{3}$'", name=op.f("ck_outgoing_payments_currency_format")
        ),
        sa.CheckConstraint(
            "converted_currency IS NULL OR converted_currency ~ '^[A-Z]{3}$'",
            name=op.f("ck_outgoing_payments_converted_currency_format"),
        ),
        sa.CheckConstraint("amount > 0", name=op.f("ck_outgoing_payments_amount_positive")),
        sa.CheckConstraint(
            "bank_charges IS NULL OR bank_charges >= 0",
            name=op.f("ck_outgoing_payments_bank_charges_non_negative"),
        ),
        sa.CheckConstraint(
            "(converted_amount IS NULL) = (converted_currency IS NULL)"
            " AND (converted_amount IS NULL) = (fx_rate IS NULL)"
            " AND (converted_amount IS NULL) = (fx_rate_date IS NULL)",
            name=op.f("ck_outgoing_payments_conversion_complete"),
        ),
        sa.CheckConstraint(
            "fx_rate IS NULL OR fx_rate > 0", name=op.f("ck_outgoing_payments_fx_rate_positive")
        ),
        sa.CheckConstraint(
            "converted_amount IS NULL OR converted_amount > 0",
            name=op.f("ck_outgoing_payments_converted_amount_positive"),
        ),
        sa.CheckConstraint(
            "status <> 'cancelled' OR (cancel_reason IS NOT NULL AND cancelled_at IS NOT NULL)",
            name=op.f("ck_outgoing_payments_cancel_reason"),
        ),
        sa.CheckConstraint(
            "status <> 'recorded' OR recorded_at IS NOT NULL",
            name=op.f("ck_outgoing_payments_recorded_at"),
        ),
        sa.ForeignKeyConstraint(
            ["payee_party_id"],
            ["parties.id"],
            name=op.f("fk_outgoing_payments_payee_party_id_parties"),
            ondelete="RESTRICT",
        ),
        sa.ForeignKeyConstraint(
            ["purchase_order_id"],
            ["purchase_orders.id"],
            name=op.f("fk_outgoing_payments_purchase_order_id_purchase_orders"),
            ondelete="RESTRICT",
        ),
        sa.ForeignKeyConstraint(
            ["bank_account_id"],
            ["company_bank_accounts.id"],
            name=op.f("fk_outgoing_payments_bank_account_id_company_bank_accounts"),
            ondelete="SET NULL",
        ),
        sa.PrimaryKeyConstraint("id", name=op.f("pk_outgoing_payments")),
    )
    op.create_index(op.f("ix_outgoing_payments_tenant_id"), "outgoing_payments", ["tenant_id"])
    op.create_index(
        op.f("ix_outgoing_payments_payee_party_id"), "outgoing_payments", ["payee_party_id"]
    )
    op.create_index(
        op.f("ix_outgoing_payments_purchase_order_id"), "outgoing_payments", ["purchase_order_id"]
    )
    op.create_index(
        "uq_outgoing_payments_tenant_ref", "outgoing_payments", ["tenant_id", "ref"], unique=True
    )
    op.create_index(
        "ix_outgoing_payments_status",
        "outgoing_payments",
        ["tenant_id", "status", "payment_date"],
    )

    for table in NEW_TABLES:
        for stmt in tenant_rls_sql(table):
            op.execute(stmt)

    # ---------------------------------------------------------------- record subjects
    for table in (*SUBJECT_TABLES, *NULLABLE_SUBJECT_TABLES):
        current = _subjects(table)
        if NEW_SUBJECT not in current:
            _set_subjects(table, [*current, NEW_SUBJECT])


def downgrade() -> None:
    for table in (*SUBJECT_TABLES, *NULLABLE_SUBJECT_TABLES):
        _unforced(table, f"DELETE FROM {table} WHERE subject_type = '{NEW_SUBJECT}'")
        _set_subjects(table, [s for s in _subjects(table) if s != NEW_SUBJECT])
    _unforced("tasks", f"DELETE FROM tasks WHERE record_type = '{NEW_SUBJECT}'")

    op.drop_index("ix_outgoing_payments_status", table_name="outgoing_payments")
    op.drop_index("uq_outgoing_payments_tenant_ref", table_name="outgoing_payments")
    op.drop_index(op.f("ix_outgoing_payments_purchase_order_id"), table_name="outgoing_payments")
    op.drop_index(op.f("ix_outgoing_payments_payee_party_id"), table_name="outgoing_payments")
    op.drop_index(op.f("ix_outgoing_payments_tenant_id"), table_name="outgoing_payments")
    op.drop_table("outgoing_payments")

    # Advances can't be represented before this revision. Their applications stay as ordinary
    # allocations of the receipt (they settle those invoices); a proforma settled by an advance
    # gets that amount back as outstanding; receipts count only their live allocations again.
    _unforced(
        "invoices",
        """
        UPDATE invoices i SET
            settled_amount = i.settled_amount - a.held,
            outstanding_amount = i.outstanding_amount + a.held,
            status = CASE
                WHEN i.outstanding_amount + a.held = 0 THEN i.status
                WHEN i.settled_amount - a.held > 0 THEN 'partially_paid'
                ELSE 'open' END,
            settled_on = CASE WHEN i.outstanding_amount + a.held = 0 THEN i.settled_on END
        FROM (
            SELECT proforma_invoice_id AS id, sum(amount) AS held FROM order_advances
            WHERE proforma_invoice_id IS NOT NULL AND status <> 'released'
            GROUP BY proforma_invoice_id
        ) a
        WHERE i.id = a.id AND i.status NOT IN ('draft', 'cancelled')
        """,
    )
    _unforced(
        "payments_received",
        """
        UPDATE payments_received p SET allocated_amount = coalesce((
            SELECT sum(a.amount) FROM payment_allocations a
            WHERE a.payment_id = p.id AND a.reversed_at IS NULL), 0)
        """,
        """
        UPDATE payments_received SET status = CASE
            WHEN allocated_amount = 0 THEN 'unallocated'
            WHEN allocated_amount = amount THEN 'allocated'
            ELSE 'partially_allocated' END
        """,
    )
    op.drop_index(op.f("ix_payment_allocations_advance_id"), table_name="payment_allocations")
    op.drop_constraint(
        op.f("fk_payment_allocations_advance_id_order_advances"),
        "payment_allocations",
        type_="foreignkey",
    )
    op.drop_column("payment_allocations", "advance_id")

    op.drop_index("ix_order_advances_customer", table_name="order_advances")
    op.drop_index("ix_order_advances_order", table_name="order_advances")
    op.drop_index(op.f("ix_order_advances_proforma_invoice_id"), table_name="order_advances")
    op.drop_index(op.f("ix_order_advances_payment_id"), table_name="order_advances")
    op.drop_index(op.f("ix_order_advances_tenant_id"), table_name="order_advances")
    op.drop_table("order_advances")

    op.drop_constraint(op.f("ck_invoices_booked_base_currency_format"), "invoices", type_="check")
    op.drop_constraint(op.f("ck_invoices_booked_rate_positive"), "invoices", type_="check")
    op.drop_constraint(op.f("ck_invoices_booked_rate_complete"), "invoices", type_="check")
    op.drop_constraint(
        op.f("fk_invoices_booked_fx_rate_id_fx_rates"), "invoices", type_="foreignkey"
    )
    for column in (
        "booked_base_currency",
        "booked_fx_rate_id",
        "booked_fx_rate_source",
        "booked_fx_rate_date",
        "booked_fx_rate",
    ):
        op.drop_column("invoices", column)
