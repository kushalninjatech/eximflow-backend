"""job work and subcontracting: orders, issues, receipts, consumptions and linked bills

Revision ID: 0530
Revises: 0582
Create Date: 2026-12-05

Written by hand (#301, BM-74, ADR 0414).

`down_revision` is "0582", not the "0075" the ticket reserved: "0075" was the head when the ticket
was written and the chain has moved on; one head on the branch (ADR 0006).

- New tenant tables (forced RLS): `job_work_orders` (entity-scoped, ADR 0130: the
  `set_entity_id` trigger takes the entity from the linked sales order, else the caller's or the
  default), `job_work_issues`, `job_work_receipts`, `job_work_receipt_lines`,
  `job_work_consumptions` and `job_work_order_bills`.
- Value sets widened (read from the catalog and extended, so this composes with other migrations
  that widen them in either order): `lots.source` + `job_work`, `stock_movements.kind` +
  `issue_job_work`, `vendor_bill_lines.cost_category` + `processing`,
  `vendor_bill_allocations.subject_type` + `job_work_order`.
- Record subjects gain `job_work_order` on comments, file links, interactions, outbound messages,
  message templates and desk cases.

The downgrade keeps stock: job-work lots become opening stock and job-work issue movements plain
issues, processing bill lines `other`. What was recorded about job work orders goes with them.
FORCE ROW LEVEL SECURITY hides rows even from the owner, so the downgrade's clean-up lifts it for
its statements inside this migration's transaction and puts it back.
"""

from __future__ import annotations

import re
from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

from app.db.rls import tenant_rls_sql

revision: str = "0530"
down_revision: str | None = "0582"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None

NEW_TABLES = (
    "job_work_orders",
    "job_work_issues",
    "job_work_receipts",
    "job_work_receipt_lines",
    "job_work_consumptions",
    "job_work_order_bills",
)
NEW_SUBJECT = "job_work_order"
SUBJECT_TABLES = ("comments", "file_links", "interactions", "outbound_messages", "desk_cases")
NULLABLE_SUBJECT_TABLES = ("message_templates",)
# (table, column, value added, nullable column, value the downgrade turns it into)
WIDENED = (
    ("lots", "source", "job_work", False, "opening"),
    ("stock_movements", "kind", "issue_job_work", False, "issue"),
    ("vendor_bill_lines", "cost_category", "processing", True, "other"),
    ("vendor_bill_allocations", "subject_type", "job_work_order", False, None),
)
STATUSES = ("draft", "issued", "in_process", "partly_received", "completed", "cancelled")
BASES = ("per_unit", "lump_sum")
GOODS_CLASSES = ("input", "capital_goods")
LINE_KINDS = ("output", "scrap", "returned_material")
QUANTITY = sa.Numeric(precision=18, scale=4)
MONEY = sa.Numeric(precision=18, scale=4)
PERCENT = sa.Numeric(precision=9, scale=4)


def _in(column: str, values: Sequence[str]) -> str:
    listed = ", ".join(f"'{v}'" for v in values)
    return f"{column} IN ({listed})"


def _unforced(table: str, *statements: str) -> None:
    op.execute(f"ALTER TABLE {table} NO FORCE ROW LEVEL SECURITY")
    for statement in statements:
        op.execute(statement)
    op.execute(f"ALTER TABLE {table} FORCE ROW LEVEL SECURITY")


def _allowed(table: str, column: str) -> list[str]:
    """The values the table's `<column>_valid` CHECK allows today, read from the catalog."""
    definition = (
        op.get_bind()
        .execute(
            sa.text(
                "SELECT pg_get_constraintdef(c.oid) FROM pg_constraint c"
                " WHERE c.conrelid = CAST(:table AS regclass) AND c.conname = :name"
            ),
            {"table": table, "name": f"ck_{table}_{column}_valid"},
        )
        .scalar_one()
    )
    return list(dict.fromkeys(re.findall(r"'([a-z_]+)'", str(definition))))


def _set_allowed(table: str, column: str, values: Sequence[str], *, nullable: bool) -> None:
    name = f"ck_{table}_{column}_valid"
    expr = _in(column, values)
    if nullable:
        expr = f"{column} IS NULL OR {expr}"
    op.execute(f"ALTER TABLE {table} DROP CONSTRAINT {name}")
    op.execute(f"ALTER TABLE {table} ADD CONSTRAINT {name} CHECK ({expr})")


def _common(table: str) -> list[sa.Column[object]]:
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
    ]


def _fk(table: str, column: str, target: str, ondelete: str) -> sa.ForeignKeyConstraint:
    return sa.ForeignKeyConstraint(
        [column],
        [f"{target}.id"],
        name=op.f(f"fk_{table}_{column}_{target}"),
        ondelete=ondelete,
    )


def _ck(table: str, name: str, expr: str) -> sa.CheckConstraint:
    return sa.CheckConstraint(expr, name=op.f(f"ck_{table}_{name}"))


def _indexes(table: str, columns: Sequence[str]) -> None:
    for column in columns:
        op.create_index(op.f(f"ix_{table}_{column}"), table, [column])


def upgrade() -> None:
    # ---------------------------------------------------------------- the order
    t = "job_work_orders"
    op.create_table(
        t,
        sa.Column("ref", sa.String(length=32), nullable=False),
        sa.Column("job_worker_id", sa.Uuid(), nullable=False),
        sa.Column("process", sa.Text(), nullable=False),
        sa.Column("sales_order_id", sa.Uuid(), nullable=True),
        sa.Column("output_product_id", sa.Uuid(), nullable=False),
        sa.Column("output_quantity", QUANTITY, nullable=False),
        sa.Column("output_unit", sa.String(length=8), nullable=False),
        sa.Column("allowed_loss_pct", PERCENT, server_default=sa.text("0"), nullable=False),
        sa.Column("charge_amount", MONEY, nullable=True),
        sa.Column("charge_basis", sa.String(length=16), nullable=True),
        sa.Column("currency", sa.String(length=3), nullable=True),
        sa.Column("due_on", sa.Date(), nullable=True),
        sa.Column("status", sa.String(length=24), nullable=False),
        sa.Column("status_reason", sa.Text(), nullable=True),
        sa.Column("entity_id", sa.Uuid(), nullable=False),
        *_common(t),
        sa.Column("created_by", sa.Uuid(), nullable=True),
        sa.Column("updated_by", sa.Uuid(), nullable=True),
        sa.Column("archived_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("version", sa.Integer(), nullable=False),
        _ck(t, "status_valid", _in("status", STATUSES)),
        _ck(t, "charge_basis_valid", f"charge_basis IS NULL OR {_in('charge_basis', BASES)}"),
        _ck(t, "output_quantity_positive", "output_quantity > 0"),
        _ck(t, "allowed_loss_range", "allowed_loss_pct >= 0 AND allowed_loss_pct <= 100"),
        _ck(t, "charge_non_negative", "charge_amount IS NULL OR charge_amount >= 0"),
        _ck(t, "charge_has_basis", "(charge_amount IS NULL) = (charge_basis IS NULL)"),
        _ck(t, "charge_has_currency", "charge_amount IS NULL OR currency IS NOT NULL"),
        _ck(t, "currency_format", "currency IS NULL OR currency ~ '^[A-Z]{3}$'"),
        _ck(t, "cancelled_has_reason", "status <> 'cancelled' OR status_reason IS NOT NULL"),
        _fk(t, "job_worker_id", "parties", "RESTRICT"),
        _fk(t, "sales_order_id", "sales_orders", "RESTRICT"),
        _fk(t, "output_product_id", "products", "RESTRICT"),
        sa.ForeignKeyConstraint(
            ["entity_id"],
            ["legal_entities.id"],
            name=op.f("fk_job_work_orders_entity_id_legal_entities"),
            ondelete="RESTRICT",
        ),
        sa.PrimaryKeyConstraint("id", name=op.f("pk_job_work_orders")),
    )
    _indexes(t, ("tenant_id", "entity_id", "job_worker_id", "sales_order_id", "output_product_id"))
    op.create_index("uq_job_work_orders_tenant_ref", t, ["tenant_id", "ref"], unique=True)
    op.create_index("ix_job_work_orders_status", t, ["tenant_id", "status", "created_at"])
    op.create_index("ix_job_work_orders_created", t, ["tenant_id", "created_at", "id"])
    # The entity of the linked sales order, else the caller's or the default (ADR 0130 §2).
    op.execute(
        "CREATE TRIGGER trg_job_work_orders_entity BEFORE INSERT ON job_work_orders FOR EACH ROW "
        "EXECUTE FUNCTION set_entity_id('sales_orders', 'sales_order_id')"
    )

    # ---------------------------------------------------------------- material sent
    t = "job_work_issues"
    op.create_table(
        t,
        sa.Column("order_id", sa.Uuid(), nullable=False),
        sa.Column("product_id", sa.Uuid(), nullable=False),
        sa.Column("lot_id", sa.Uuid(), nullable=True),
        sa.Column("quantity", QUANTITY, nullable=False),
        sa.Column("unit", sa.String(length=8), nullable=False),
        sa.Column("lot_quantity", QUANTITY, nullable=True),
        sa.Column("lot_unit", sa.String(length=8), nullable=True),
        sa.Column("unit_cost", MONEY, nullable=True),
        sa.Column("cost_currency", sa.String(length=3), nullable=True),
        sa.Column("stock_movement_id", sa.Uuid(), nullable=True),
        sa.Column("goods_class", sa.String(length=16), nullable=False),
        sa.Column("issued_on", sa.Date(), nullable=False),
        sa.Column("dispatch_ref", sa.String(length=80), nullable=True),
        sa.Column("due_back_on", sa.Date(), nullable=True),
        sa.Column("created_by", sa.Uuid(), nullable=True),
        *_common(t),
        _ck(t, "goods_class_valid", _in("goods_class", GOODS_CLASSES)),
        _ck(t, "quantity_positive", "quantity > 0"),
        _ck(t, "lot_quantity", "(lot_id IS NULL) = (lot_quantity IS NULL AND lot_unit IS NULL)"),
        _ck(t, "lot_quantity_positive", "lot_quantity IS NULL OR lot_quantity > 0"),
        _ck(t, "cost_has_currency", "(unit_cost IS NULL) = (cost_currency IS NULL)"),
        _ck(t, "cost_from_lot", "unit_cost IS NULL OR lot_id IS NOT NULL"),
        _ck(t, "due_back_after_issue", "due_back_on IS NULL OR due_back_on >= issued_on"),
        _fk(t, "order_id", "job_work_orders", "CASCADE"),
        _fk(t, "product_id", "products", "RESTRICT"),
        _fk(t, "lot_id", "lots", "RESTRICT"),
        _fk(t, "stock_movement_id", "stock_movements", "RESTRICT"),
        sa.PrimaryKeyConstraint("id", name=op.f("pk_job_work_issues")),
    )
    _indexes(t, ("tenant_id", "order_id", "product_id", "lot_id"))
    op.create_index("ix_job_work_issues_order", t, ["tenant_id", "order_id", "created_at"])

    # ---------------------------------------------------------------- what came back
    t = "job_work_receipts"
    op.create_table(
        t,
        sa.Column("order_id", sa.Uuid(), nullable=False),
        sa.Column("received_on", sa.Date(), nullable=False),
        sa.Column("return_ref", sa.String(length=80), nullable=True),
        sa.Column("return_date", sa.Date(), nullable=True),
        sa.Column("location_id", sa.Uuid(), nullable=True),
        sa.Column("notes", sa.Text(), nullable=True),
        sa.Column("created_by", sa.Uuid(), nullable=True),
        *_common(t),
        _fk(t, "order_id", "job_work_orders", "CASCADE"),
        _fk(t, "location_id", "locations", "RESTRICT"),
        sa.PrimaryKeyConstraint("id", name=op.f("pk_job_work_receipts")),
    )
    _indexes(t, ("tenant_id", "order_id"))
    op.create_index("ix_job_work_receipts_order", t, ["tenant_id", "order_id", "created_at"])

    t = "job_work_receipt_lines"
    op.create_table(
        t,
        sa.Column("receipt_id", sa.Uuid(), nullable=False),
        sa.Column("order_id", sa.Uuid(), nullable=False),
        sa.Column("line_no", sa.Integer(), nullable=False),
        sa.Column("kind", sa.String(length=24), nullable=False),
        sa.Column("product_id", sa.Uuid(), nullable=False),
        sa.Column("quantity", QUANTITY, nullable=False),
        sa.Column("unit", sa.String(length=8), nullable=False),
        sa.Column("batch_number", sa.String(length=100), nullable=True),
        sa.Column("order_quantity", QUANTITY, nullable=True),
        sa.Column("lot_id", sa.Uuid(), nullable=True),
        sa.Column("unit_cost", MONEY, nullable=True),
        sa.Column("cost_currency", sa.String(length=3), nullable=True),
        sa.Column("cost_incomplete", sa.Boolean(), nullable=False),
        *_common(t),
        _ck(t, "kind_valid", _in("kind", LINE_KINDS)),
        _ck(t, "line_no_positive", "line_no >= 1"),
        _ck(t, "quantity_positive", "quantity > 0"),
        _ck(t, "cost_has_currency", "(unit_cost IS NULL) = (cost_currency IS NULL)"),
        _ck(t, "unit_cost_non_negative", "unit_cost IS NULL OR unit_cost >= 0"),
        sa.UniqueConstraint("receipt_id", "line_no", name="uq_job_work_receipt_lines_line_no"),
        _fk(t, "receipt_id", "job_work_receipts", "CASCADE"),
        _fk(t, "order_id", "job_work_orders", "CASCADE"),
        _fk(t, "product_id", "products", "RESTRICT"),
        _fk(t, "lot_id", "lots", "RESTRICT"),
        sa.PrimaryKeyConstraint("id", name=op.f("pk_job_work_receipt_lines")),
    )
    _indexes(t, ("tenant_id", "receipt_id", "order_id", "product_id", "lot_id"))
    op.create_index("ix_job_work_receipt_lines_order", t, ["tenant_id", "order_id", "kind"])

    t = "job_work_consumptions"
    op.create_table(
        t,
        sa.Column("receipt_line_id", sa.Uuid(), nullable=False),
        sa.Column("issue_id", sa.Uuid(), nullable=False),
        sa.Column("quantity", QUANTITY, nullable=False),
        sa.Column("unit", sa.String(length=8), nullable=False),
        sa.Column("loss_quantity", QUANTITY, nullable=False),
        sa.Column("issue_quantity", QUANTITY, nullable=False),
        sa.Column("issue_loss", QUANTITY, nullable=False),
        *_common(t),
        _ck(t, "quantity_positive", "quantity > 0"),
        _ck(t, "loss_non_negative", "loss_quantity >= 0"),
        _ck(t, "issue_quantities_positive", "issue_quantity > 0 AND issue_loss >= 0"),
        _fk(t, "receipt_line_id", "job_work_receipt_lines", "CASCADE"),
        _fk(t, "issue_id", "job_work_issues", "RESTRICT"),
        sa.PrimaryKeyConstraint("id", name=op.f("pk_job_work_consumptions")),
    )
    _indexes(t, ("tenant_id", "receipt_line_id", "issue_id"))
    op.create_index("ix_job_work_consumptions_issue", t, ["tenant_id", "issue_id"])

    # ---------------------------------------------------------------- the job worker's bills
    t = "job_work_order_bills"
    op.create_table(
        t,
        sa.Column("order_id", sa.Uuid(), nullable=False),
        sa.Column("vendor_bill_id", sa.Uuid(), nullable=False),
        sa.Column("created_by", sa.Uuid(), nullable=True),
        *_common(t),
        sa.UniqueConstraint("order_id", "vendor_bill_id", name="uq_job_work_order_bills_link"),
        _fk(t, "order_id", "job_work_orders", "CASCADE"),
        _fk(t, "vendor_bill_id", "vendor_bills", "RESTRICT"),
        sa.PrimaryKeyConstraint("id", name=op.f("pk_job_work_order_bills")),
    )
    _indexes(t, ("tenant_id", "order_id", "vendor_bill_id"))

    for table in NEW_TABLES:
        for stmt in tenant_rls_sql(table):
            op.execute(stmt)

    # ---------------------------------------------------------------- widened value sets
    for table, column, value, nullable, _ in WIDENED:
        current = _allowed(table, column)
        if value not in current:
            _set_allowed(table, column, [*current, value], nullable=nullable)

    # ---------------------------------------------------------------- record subjects
    for table in (*SUBJECT_TABLES, *NULLABLE_SUBJECT_TABLES):
        current = _allowed(table, "subject_type")
        if NEW_SUBJECT not in current:
            _set_allowed(
                table,
                "subject_type",
                [*current, NEW_SUBJECT],
                nullable=table in NULLABLE_SUBJECT_TABLES,
            )


def downgrade() -> None:
    # What was recorded about job work orders goes with them.
    for table in (*SUBJECT_TABLES, *NULLABLE_SUBJECT_TABLES):
        _unforced(table, f"DELETE FROM {table} WHERE subject_type = '{NEW_SUBJECT}'")
        _set_allowed(
            table,
            "subject_type",
            [s for s in _allowed(table, "subject_type") if s != NEW_SUBJECT],
            nullable=table in NULLABLE_SUBJECT_TABLES,
        )
    _unforced("tasks", f"DELETE FROM tasks WHERE record_type = '{NEW_SUBJECT}'")

    # Stock and bills stay: their job-work values become the nearest older ones.
    for table, column, value, nullable, fallback in WIDENED:
        if fallback is not None:
            _unforced(
                table, f"UPDATE {table} SET {column} = '{fallback}' WHERE {column} = '{value}'"
            )
        else:
            _unforced(table, f"DELETE FROM {table} WHERE {column} = '{value}'")
        _set_allowed(
            table,
            column,
            [v for v in _allowed(table, column) if v != value],
            nullable=nullable,
        )

    for table in reversed(NEW_TABLES):
        if table == "job_work_orders":
            op.execute("DROP TRIGGER trg_job_work_orders_entity ON job_work_orders")
        op.drop_table(table)
