"""returns and re-imports: goods a buyer rejected, their credit note and the re-import shipment

Revision ID: 0529
Revises: 0528
Create Date: 2026-12-05

Written by hand (#294, BM-158, ADR 0413).

`down_revision` is "0520", not the "0075" the ticket reserved: "0075" was the head when the ticket
was written and the chain has moved on; one head on the branch (ADR 0006).

- New tenant tables (forced RLS): `returns` (entity-scoped, ADR 0130: the `set_entity_id` trigger
  takes the entity from the original shipment, else the invoice) and `return_lines` (each line's
  value is frozen there when the return is agreed: what the credit note booked).
- `shipments.reimport_of` (JSONB, null): on a re-import shipment, the export it brings back.
- Record subjects gain `return` on comments, file links, interactions, outbound messages, message
  templates and desk cases. The subject CHECKs are read from the catalog and extended, so this
  composes with other migrations that add subjects in either order; the downgrade removes only
  this value (and what was recorded about returns).

FORCE ROW LEVEL SECURITY hides rows even from the owner, so the downgrade's clean-up lifts it for
its statements inside this migration's transaction and puts it back.
"""

from __future__ import annotations

import re
from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects import postgresql

from app.db.rls import tenant_rls_sql

revision: str = "0529"
down_revision: str | None = "0528"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None

NEW_TABLES = ("returns", "return_lines")
NEW_SUBJECT = "return"
SUBJECT_TABLES = ("comments", "file_links", "interactions", "outbound_messages", "desk_cases")
# Tables whose subject is optional (message templates).
NULLABLE_SUBJECT_TABLES = ("message_templates",)
STATUSES = ("open", "agreed", "in_transit", "received", "closed", "cancelled")
RESOLUTIONS = ("credit_note", "replacement", "repair", "discount_kept", "write_off")
REASONS = ("quality", "damage", "wrong_item", "short_shelf_life", "excess", "other")
QUANTITY = sa.Numeric(precision=18, scale=4)
MONEY = sa.Numeric(precision=18, scale=4)


def _in(column: str, values: Sequence[str]) -> str:
    listed = ", ".join(f"'{v}'" for v in values)
    return f"{column} IN ({listed})"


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
    expr = _in("subject_type", values)
    if table in NULLABLE_SUBJECT_TABLES:
        expr = f"subject_type IS NULL OR {expr}"
    op.execute(f"ALTER TABLE {table} DROP CONSTRAINT {name}")
    op.execute(f"ALTER TABLE {table} ADD CONSTRAINT {name} CHECK ({expr})")


def upgrade() -> None:
    # ---------------------------------------------------------------- the return
    op.create_table(
        "returns",
        sa.Column("ref", sa.String(length=32), nullable=False),
        sa.Column("buyer_id", sa.Uuid(), nullable=False),
        sa.Column("shipment_id", sa.Uuid(), nullable=False),
        sa.Column("invoice_id", sa.Uuid(), nullable=True),
        sa.Column("resolution", sa.String(length=16), nullable=False),
        sa.Column("physical_return", sa.Boolean(), nullable=False),
        sa.Column("status", sa.String(length=16), nullable=False),
        sa.Column("status_reason", sa.Text(), nullable=True),
        sa.Column("invoice_note_id", sa.Uuid(), nullable=True),
        sa.Column("reimport_shipment_id", sa.Uuid(), nullable=True),
        sa.Column("entity_id", sa.Uuid(), nullable=False),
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
        sa.Column("archived_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("version", sa.Integer(), nullable=False),
        sa.CheckConstraint(_in("status", STATUSES), name=op.f("ck_returns_status_valid")),
        sa.CheckConstraint(
            _in("resolution", RESOLUTIONS), name=op.f("ck_returns_resolution_valid")
        ),
        sa.CheckConstraint(
            "status <> 'cancelled' OR status_reason IS NOT NULL",
            name=op.f("ck_returns_cancelled_has_reason"),
        ),
        sa.CheckConstraint(
            "invoice_note_id IS NULL OR resolution = 'credit_note'",
            name=op.f("ck_returns_note_for_credit_note"),
        ),
        sa.CheckConstraint(
            "reimport_shipment_id IS NULL OR physical_return",
            name=op.f("ck_returns_reimport_when_physical"),
        ),
        sa.ForeignKeyConstraint(
            ["buyer_id"],
            ["parties.id"],
            name=op.f("fk_returns_buyer_id_parties"),
            ondelete="RESTRICT",
        ),
        sa.ForeignKeyConstraint(
            ["shipment_id"],
            ["shipments.id"],
            name=op.f("fk_returns_shipment_id_shipments"),
            ondelete="RESTRICT",
        ),
        sa.ForeignKeyConstraint(
            ["invoice_id"],
            ["invoices.id"],
            name=op.f("fk_returns_invoice_id_invoices"),
            ondelete="RESTRICT",
        ),
        sa.ForeignKeyConstraint(
            ["invoice_note_id"],
            ["invoice_notes.id"],
            name=op.f("fk_returns_invoice_note_id_invoice_notes"),
            ondelete="RESTRICT",
        ),
        sa.ForeignKeyConstraint(
            ["reimport_shipment_id"],
            ["shipments.id"],
            name=op.f("fk_returns_reimport_shipment_id_shipments"),
            ondelete="RESTRICT",
        ),
        sa.ForeignKeyConstraint(
            ["entity_id"],
            ["legal_entities.id"],
            name=op.f("fk_returns_entity_id_legal_entities"),
            ondelete="RESTRICT",
        ),
        sa.PrimaryKeyConstraint("id", name=op.f("pk_returns")),
    )
    op.create_index(op.f("ix_returns_tenant_id"), "returns", ["tenant_id"])
    op.create_index(op.f("ix_returns_entity_id"), "returns", ["entity_id"])
    op.create_index(op.f("ix_returns_buyer_id"), "returns", ["buyer_id"])
    op.create_index(op.f("ix_returns_shipment_id"), "returns", ["shipment_id"])
    op.create_index(op.f("ix_returns_invoice_id"), "returns", ["invoice_id"])
    op.create_index("uq_returns_tenant_ref", "returns", ["tenant_id", "ref"], unique=True)
    op.create_index("ix_returns_status", "returns", ["tenant_id", "status", "created_at"])
    op.create_index("ix_returns_created", "returns", ["tenant_id", "created_at", "id"])
    # The entity of the original shipment, else of the invoice (ADR 0130 §2).
    op.execute(
        "CREATE TRIGGER trg_returns_entity BEFORE INSERT ON returns FOR EACH ROW EXECUTE "
        "FUNCTION set_entity_id('shipments', 'shipment_id', 'invoices', 'invoice_id')"
    )

    # ---------------------------------------------------------------- its lines
    op.create_table(
        "return_lines",
        sa.Column("return_id", sa.Uuid(), nullable=False),
        sa.Column("shipment_line_id", sa.Uuid(), nullable=True),
        sa.Column("invoice_line_id", sa.Uuid(), nullable=True),
        sa.Column("product_id", sa.Uuid(), nullable=False),
        sa.Column("quantity", QUANTITY, nullable=False),
        sa.Column("unit", sa.String(length=8), nullable=False),
        sa.Column("reason", sa.String(length=24), nullable=False),
        sa.Column("note", sa.Text(), nullable=True),
        sa.Column("value_amount", MONEY, nullable=True),
        sa.Column("value_currency", sa.String(length=3), nullable=True),
        sa.Column("id", sa.Uuid(), nullable=False),
        sa.Column("tenant_id", sa.Uuid(), nullable=False),
        sa.CheckConstraint(_in("reason", REASONS), name=op.f("ck_return_lines_reason_valid")),
        sa.CheckConstraint("quantity > 0", name=op.f("ck_return_lines_quantity_positive")),
        sa.CheckConstraint(
            "(value_amount IS NULL) = (value_currency IS NULL)",
            name=op.f("ck_return_lines_value_has_currency"),
        ),
        sa.ForeignKeyConstraint(
            ["return_id"],
            ["returns.id"],
            name=op.f("fk_return_lines_return_id_returns"),
            ondelete="CASCADE",
        ),
        sa.ForeignKeyConstraint(
            ["shipment_line_id"],
            ["shipment_lines.id"],
            name=op.f("fk_return_lines_shipment_line_id_shipment_lines"),
            ondelete="SET NULL",
        ),
        sa.ForeignKeyConstraint(
            ["product_id"],
            ["products.id"],
            name=op.f("fk_return_lines_product_id_products"),
            ondelete="RESTRICT",
        ),
        sa.PrimaryKeyConstraint("id", name=op.f("pk_return_lines")),
    )
    op.create_index(op.f("ix_return_lines_tenant_id"), "return_lines", ["tenant_id"])
    op.create_index(op.f("ix_return_lines_return_id"), "return_lines", ["return_id"])
    op.create_index(op.f("ix_return_lines_shipment_line_id"), "return_lines", ["shipment_line_id"])
    op.create_index(op.f("ix_return_lines_product_id"), "return_lines", ["product_id"])

    for table in NEW_TABLES:
        for stmt in tenant_rls_sql(table):
            op.execute(stmt)

    # ---------------------------------------------------------------- the re-import shipment
    op.add_column(
        "shipments",
        sa.Column("reimport_of", postgresql.JSONB(astext_type=sa.Text()), nullable=True),
    )

    # ---------------------------------------------------------------- record subjects
    for table in (*SUBJECT_TABLES, *NULLABLE_SUBJECT_TABLES):
        current = _subjects(table)
        if NEW_SUBJECT not in current:
            _set_subjects(table, [*current, NEW_SUBJECT])


def downgrade() -> None:
    # What was recorded about returns goes with them.
    for table in (*SUBJECT_TABLES, *NULLABLE_SUBJECT_TABLES):
        _unforced(table, f"DELETE FROM {table} WHERE subject_type = '{NEW_SUBJECT}'")
        _set_subjects(table, [s for s in _subjects(table) if s != NEW_SUBJECT])
    _unforced("tasks", f"DELETE FROM tasks WHERE record_type = '{NEW_SUBJECT}'")

    op.drop_column("shipments", "reimport_of")

    op.drop_index(op.f("ix_return_lines_product_id"), table_name="return_lines")
    op.drop_index(op.f("ix_return_lines_shipment_line_id"), table_name="return_lines")
    op.drop_index(op.f("ix_return_lines_return_id"), table_name="return_lines")
    op.drop_index(op.f("ix_return_lines_tenant_id"), table_name="return_lines")
    op.drop_table("return_lines")

    op.execute("DROP TRIGGER trg_returns_entity ON returns")
    op.drop_index("ix_returns_created", table_name="returns")
    op.drop_index("ix_returns_status", table_name="returns")
    op.drop_index("uq_returns_tenant_ref", table_name="returns")
    op.drop_index(op.f("ix_returns_invoice_id"), table_name="returns")
    op.drop_index(op.f("ix_returns_shipment_id"), table_name="returns")
    op.drop_index(op.f("ix_returns_buyer_id"), table_name="returns")
    op.drop_index(op.f("ix_returns_entity_id"), table_name="returns")
    op.drop_index(op.f("ix_returns_tenant_id"), table_name="returns")
    op.drop_table("returns")
