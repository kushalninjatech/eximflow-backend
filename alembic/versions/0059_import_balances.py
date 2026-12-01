"""import wizard: price lists and open balances

Revision ID: 0059
Revises: 0057
Create Date: 2026-12-02

ADR 0112, 0113, 0114.
- `imports.kind` widens to 24 characters and its CHECK gains the six kinds (`price_lists`,
  `open_orders`, `open_shipments`, `open_invoices`, `open_realisations`, `open_lcs`), added to the
  values the live constraint allows so kinds another branch adds survive.
- `imported_records` (tenant RLS): the records an open-balance import created, by import.
- `shipment_track_changes.source` gains `opening_balance` (live constraint, ADR 0113).
- `sales_order_lines.opening_shipped_qty`; `letters_of_credit.opening_drawn_amount` and
  `opening_settled_amount` (ADR 0114), zero for every existing row.
- `realisation_records.payment_id` / `allocation_id` become nullable together (an opening entry).

Downgrade removes exactly what this adds. It deletes the imports of the six kinds and the
track-history rows written as opening balances (their CHECK values go away), and refuses while an
opening realisation entry exists (there is no payment to give it back).
"""

from __future__ import annotations

import re
from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

from app.db.rls import tenant_rls_sql

revision: str = "0059"
down_revision: str | None = "0057"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None

KINDS = (
    "price_lists",
    "open_orders",
    "open_shipments",
    "open_invoices",
    "open_realisations",
    "open_lcs",
)
SUBJECTS = (
    "price_list",
    "sales_order",
    "shipment",
    "invoice",
    "realisation_record",
    "letter_of_credit",
)
OPENING_SOURCE = "opening_balance"


def _name(table: str, column: str) -> str:
    return f"ck_{table}_{column}_valid"


def _live_values(table: str, column: str) -> tuple[str, ...]:
    """The values the column's CHECK allows today (whatever migrations ran before)."""
    definition = (
        op.get_bind()
        .execute(
            sa.text(
                "SELECT pg_get_constraintdef(oid) FROM pg_constraint "
                "WHERE conname = :name AND conrelid = CAST(:table AS regclass)"
            ),
            {"name": _name(table, column), "table": table},
        )
        .scalar_one()
    )
    return tuple(dict.fromkeys(re.findall(r"'([^']+)'", str(definition))))


def _set(table: str, column: str, values: Sequence[str]) -> None:
    allowed = ", ".join(f"'{v}'" for v in values)
    op.execute(f"ALTER TABLE {table} DROP CONSTRAINT IF EXISTS {_name(table, column)}")
    op.execute(
        f"ALTER TABLE {table} ADD CONSTRAINT {_name(table, column)} CHECK ({column} IN ({allowed}))"
    )


def _unforced(table: str, *statements: str) -> None:
    """Statements over every tenant's rows: FORCE RLS hides them even from the owner, so it is
    lifted for these statements, inside the migration's transaction (ADR 0073 §5)."""
    op.execute(f"ALTER TABLE {table} NO FORCE ROW LEVEL SECURITY")
    for statement in statements:
        op.execute(statement)
    op.execute(f"ALTER TABLE {table} FORCE ROW LEVEL SECURITY")


def upgrade() -> None:
    # ---------------------------------------------------------------- import kinds
    op.alter_column(
        "imports",
        "kind",
        existing_type=sa.String(length=16),
        type_=sa.String(length=24),
        existing_nullable=False,
    )
    current = _live_values("imports", "kind")
    _set("imports", "kind", [*current, *(k for k in KINDS if k not in current)])

    # ---------------------------------------------------------------- imported records
    kinds = ", ".join(f"'{k}'" for k in KINDS)
    subjects = ", ".join(f"'{s}'" for s in SUBJECTS)
    op.create_table(
        "imported_records",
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
        sa.Column("import_id", sa.Uuid(), nullable=False),
        sa.Column("kind", sa.String(length=24), nullable=False),
        sa.Column("subject_type", sa.String(length=32), nullable=False),
        sa.Column("subject_id", sa.Uuid(), nullable=False),
        sa.Column("row_numbers", sa.ARRAY(sa.Integer()), nullable=False),
        sa.CheckConstraint(f"kind IN ({kinds})", name=op.f("ck_imported_records_kind_valid")),
        sa.CheckConstraint(
            f"subject_type IN ({subjects})", name=op.f("ck_imported_records_subject_type_valid")
        ),
        sa.ForeignKeyConstraint(
            ["import_id"],
            ["imports.id"],
            name=op.f("fk_imported_records_import_id_imports"),
            ondelete="RESTRICT",
        ),
        sa.PrimaryKeyConstraint("id", name=op.f("pk_imported_records")),
        sa.UniqueConstraint(
            "tenant_id",
            "subject_type",
            "subject_id",
            name=op.f("uq_imported_records_tenant_id"),
        ),
    )
    op.create_index(op.f("ix_imported_records_tenant_id"), "imported_records", ["tenant_id"])
    op.create_index("ix_imported_records_import", "imported_records", ["import_id", "subject_type"])
    for statement in tenant_rls_sql("imported_records"):
        op.execute(statement)

    # ---------------------------------------------------------------- shipment opening balance
    current = _live_values("shipment_track_changes", "source")
    if OPENING_SOURCE not in current:
        _set("shipment_track_changes", "source", [*current, OPENING_SOURCE])

    # ---------------------------------------------------------------- opening amounts
    op.add_column(
        "sales_order_lines",
        sa.Column(
            "opening_shipped_qty",
            sa.Numeric(precision=18, scale=4),
            server_default=sa.text("0"),
            nullable=False,
        ),
    )
    op.create_check_constraint(
        op.f("ck_sales_order_lines_opening_shipped_qty_range"),
        "sales_order_lines",
        "opening_shipped_qty >= 0 AND cancelled_qty + opening_shipped_qty <= quantity",
    )
    for column in ("opening_drawn_amount", "opening_settled_amount"):
        op.add_column(
            "letters_of_credit",
            sa.Column(
                column,
                sa.Numeric(precision=18, scale=4),
                server_default=sa.text("0"),
                nullable=False,
            ),
        )
    op.create_check_constraint(
        op.f("ck_letters_of_credit_opening_utilisation_range"),
        "letters_of_credit",
        "opening_settled_amount >= 0 AND opening_settled_amount <= opening_drawn_amount",
    )
    op.alter_column("realisation_records", "payment_id", existing_type=sa.Uuid(), nullable=True)
    op.alter_column("realisation_records", "allocation_id", existing_type=sa.Uuid(), nullable=True)
    op.create_check_constraint(
        op.f("ck_realisation_records_payment_with_allocation"),
        "realisation_records",
        "(payment_id IS NULL) = (allocation_id IS NULL)",
    )


def downgrade() -> None:
    op.execute("ALTER TABLE realisation_records NO FORCE ROW LEVEL SECURITY")
    count = (
        op.get_bind()
        .execute(sa.text("SELECT count(*) FROM realisation_records WHERE payment_id IS NULL"))
        .scalar_one()
    )
    op.execute("ALTER TABLE realisation_records FORCE ROW LEVEL SECURITY")
    if count:
        raise RuntimeError(
            f"{count} opening realisation entries exist; they have no payment to go back to. "
            "Remove them before downgrading below 0059."
        )
    op.drop_constraint(
        op.f("ck_realisation_records_payment_with_allocation"), "realisation_records", "check"
    )
    op.alter_column("realisation_records", "allocation_id", existing_type=sa.Uuid(), nullable=False)
    op.alter_column("realisation_records", "payment_id", existing_type=sa.Uuid(), nullable=False)

    op.drop_constraint(
        op.f("ck_letters_of_credit_opening_utilisation_range"), "letters_of_credit", "check"
    )
    op.drop_column("letters_of_credit", "opening_settled_amount")
    op.drop_column("letters_of_credit", "opening_drawn_amount")
    op.drop_constraint(
        op.f("ck_sales_order_lines_opening_shipped_qty_range"), "sales_order_lines", "check"
    )
    op.drop_column("sales_order_lines", "opening_shipped_qty")

    _unforced(
        "shipment_track_changes",
        f"DELETE FROM shipment_track_changes WHERE source = '{OPENING_SOURCE}'",
    )
    current = _live_values("shipment_track_changes", "source")
    _set("shipment_track_changes", "source", [v for v in current if v != OPENING_SOURCE])

    op.drop_index("ix_imported_records_import", table_name="imported_records")
    op.drop_index(op.f("ix_imported_records_tenant_id"), table_name="imported_records")
    op.drop_table("imported_records")

    kinds = ", ".join(f"'{k}'" for k in KINDS)
    for table in ("imports", "import_rows"):
        op.execute(f"ALTER TABLE {table} NO FORCE ROW LEVEL SECURITY")
    op.execute(
        "DELETE FROM import_rows WHERE import_id IN "
        f"(SELECT id FROM imports WHERE kind IN ({kinds}))"
    )
    op.execute(f"DELETE FROM imports WHERE kind IN ({kinds})")
    for table in ("imports", "import_rows"):
        op.execute(f"ALTER TABLE {table} FORCE ROW LEVEL SECURITY")
    current = _live_values("imports", "kind")
    _set("imports", "kind", [v for v in current if v not in KINDS])
    op.alter_column(
        "imports",
        "kind",
        existing_type=sa.String(length=24),
        type_=sa.String(length=16),
        existing_nullable=False,
    )
