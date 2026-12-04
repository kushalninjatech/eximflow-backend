"""supplier RFQs: requests for quotation sent to suppliers, their quotes and the award

Revision ID: 0523
Revises: 0499
Create Date: 2026-12-04

Written by hand (#235, BM-73).

`down_revision` is "0499", not the "0075" the ticket reserved: "0075" was the head when the ticket
was written and the chain has moved on; one head on the branch (ADR 0006).

- New tenant tables (forced RLS): `supplier_rfqs` (entity-scoped, ADR 0130: the `set_entity_id`
  trigger fills the entity) and `supplier_rfq_quotes` (one live quote per supplier).
- `supplier_rfqs.awarded_quote_id` points at a quote of the same RFQ; the foreign key is added
  after both tables exist.
- Record subjects gain `supplier_rfq` on comments, file links, interactions, outbound messages,
  message templates and desk cases. The subject CHECKs are read from the catalog and extended, so
  this composes with other migrations that add subjects in either order; the downgrade removes
  only this value (and what was recorded about supplier RFQs).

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

revision: str = "0523"
down_revision: str | None = "0499"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None

NEW_TABLES = ("supplier_rfqs", "supplier_rfq_quotes")
NEW_SUBJECT = "supplier_rfq"
SUBJECT_TABLES = ("comments", "file_links", "interactions", "outbound_messages", "desk_cases")
# Tables whose subject is optional (message templates).
NULLABLE_SUBJECT_TABLES = ("message_templates",)
STATUSES = ("draft", "sent", "quoted", "awarded", "closed", "cancelled")
INCOTERMS = ("EXW", "FCA", "FAS", "FOB", "CFR", "CIF", "CPT", "CIP", "DAP", "DPU", "DDP")
MONEY = sa.Numeric(precision=18, scale=4)


def _in(column: str, values: Sequence[str], *, nullable: bool = False) -> str:
    listed = ", ".join(f"'{v}'" for v in values)
    expr = f"{column} IN ({listed})"
    return f"{column} IS NULL OR {expr}" if nullable else expr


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
    # ---------------------------------------------------------------- the RFQ
    op.create_table(
        "supplier_rfqs",
        sa.Column("ref", sa.String(length=32), nullable=False),
        sa.Column("status", sa.String(length=16), nullable=False),
        sa.Column("product_id", sa.Uuid(), nullable=False),
        sa.Column("quantity", MONEY, nullable=False),
        sa.Column("unit", sa.String(length=8), nullable=False),
        sa.Column("needed_by", sa.Date(), nullable=True),
        sa.Column("supplier_ids", postgresql.ARRAY(sa.Uuid()), nullable=False),
        sa.Column("awarded_quote_id", sa.Uuid(), nullable=True),
        sa.Column("purchase_order_id", sa.Uuid(), nullable=True),
        sa.Column("status_reason", sa.Text(), nullable=True),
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
        sa.CheckConstraint(_in("status", STATUSES), name=op.f("ck_supplier_rfqs_status_valid")),
        sa.CheckConstraint("quantity > 0", name=op.f("ck_supplier_rfqs_quantity_positive")),
        sa.CheckConstraint(
            "cardinality(supplier_ids) >= 1", name=op.f("ck_supplier_rfqs_has_supplier")
        ),
        sa.CheckConstraint(
            "status <> 'cancelled' OR status_reason IS NOT NULL",
            name=op.f("ck_supplier_rfqs_cancelled_has_reason"),
        ),
        sa.CheckConstraint(
            "status NOT IN ('awarded', 'closed') OR awarded_quote_id IS NOT NULL",
            name=op.f("ck_supplier_rfqs_awarded_has_quote"),
        ),
        sa.ForeignKeyConstraint(
            ["product_id"],
            ["products.id"],
            name=op.f("fk_supplier_rfqs_product_id_products"),
            ondelete="RESTRICT",
        ),
        sa.ForeignKeyConstraint(
            ["purchase_order_id"],
            ["purchase_orders.id"],
            name=op.f("fk_supplier_rfqs_purchase_order_id_purchase_orders"),
            ondelete="RESTRICT",
        ),
        sa.ForeignKeyConstraint(
            ["entity_id"],
            ["legal_entities.id"],
            name=op.f("fk_supplier_rfqs_entity_id_legal_entities"),
            ondelete="RESTRICT",
        ),
        sa.PrimaryKeyConstraint("id", name=op.f("pk_supplier_rfqs")),
    )
    op.create_index(op.f("ix_supplier_rfqs_tenant_id"), "supplier_rfqs", ["tenant_id"])
    op.create_index(op.f("ix_supplier_rfqs_entity_id"), "supplier_rfqs", ["entity_id"])
    op.create_index(op.f("ix_supplier_rfqs_product_id"), "supplier_rfqs", ["product_id"])
    op.create_index(
        op.f("ix_supplier_rfqs_purchase_order_id"), "supplier_rfqs", ["purchase_order_id"]
    )
    op.create_index(
        "uq_supplier_rfqs_tenant_ref", "supplier_rfqs", ["tenant_id", "ref"], unique=True
    )
    op.create_index(
        "ix_supplier_rfqs_status", "supplier_rfqs", ["tenant_id", "status", "created_at"]
    )
    op.create_index("ix_supplier_rfqs_created", "supplier_rfqs", ["tenant_id", "created_at", "id"])
    # A root record: no parent row names the entity, so a missing one comes from the caller's
    # chosen entity, else the workspace default (ADR 0130 §2).
    op.execute(
        "CREATE TRIGGER trg_supplier_rfqs_entity BEFORE INSERT ON supplier_rfqs "
        "FOR EACH ROW EXECUTE FUNCTION set_entity_id()"
    )

    # ---------------------------------------------------------------- the quotes
    op.create_table(
        "supplier_rfq_quotes",
        sa.Column("rfq_id", sa.Uuid(), nullable=False),
        sa.Column("supplier_id", sa.Uuid(), nullable=False),
        sa.Column("unit_price", MONEY, nullable=False),
        sa.Column("currency", sa.String(length=3), nullable=False),
        sa.Column("lead_time_days", sa.Integer(), nullable=True),
        sa.Column("valid_until", sa.Date(), nullable=True),
        sa.Column("incoterm", sa.String(length=3), nullable=True),
        sa.Column("notes", sa.Text(), nullable=True),
        sa.Column("received_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column(
            "created_at",
            sa.DateTime(timezone=True),
            server_default=sa.text("now()"),
            nullable=False,
        ),
        sa.Column("id", sa.Uuid(), nullable=False),
        sa.Column("tenant_id", sa.Uuid(), nullable=False),
        sa.CheckConstraint(
            _in("incoterm", INCOTERMS, nullable=True),
            name=op.f("ck_supplier_rfq_quotes_incoterm_valid"),
        ),
        sa.CheckConstraint(
            "unit_price > 0", name=op.f("ck_supplier_rfq_quotes_unit_price_positive")
        ),
        sa.CheckConstraint(
            "currency ~ '^[A-Z]{3}$'", name=op.f("ck_supplier_rfq_quotes_currency_format")
        ),
        sa.CheckConstraint(
            "lead_time_days IS NULL OR lead_time_days >= 0",
            name=op.f("ck_supplier_rfq_quotes_lead_time_valid"),
        ),
        sa.ForeignKeyConstraint(
            ["rfq_id"],
            ["supplier_rfqs.id"],
            name=op.f("fk_supplier_rfq_quotes_rfq_id_supplier_rfqs"),
            ondelete="RESTRICT",
        ),
        sa.ForeignKeyConstraint(
            ["supplier_id"],
            ["parties.id"],
            name=op.f("fk_supplier_rfq_quotes_supplier_id_parties"),
            ondelete="RESTRICT",
        ),
        sa.PrimaryKeyConstraint("id", name=op.f("pk_supplier_rfq_quotes")),
        sa.UniqueConstraint("rfq_id", "supplier_id", name="uq_supplier_rfq_quotes_supplier"),
    )
    op.create_index(op.f("ix_supplier_rfq_quotes_tenant_id"), "supplier_rfq_quotes", ["tenant_id"])
    op.create_index(op.f("ix_supplier_rfq_quotes_rfq_id"), "supplier_rfq_quotes", ["rfq_id"])
    op.create_index(
        op.f("ix_supplier_rfq_quotes_supplier_id"), "supplier_rfq_quotes", ["supplier_id"]
    )
    op.create_foreign_key(
        op.f("fk_supplier_rfqs_awarded_quote_id_supplier_rfq_quotes"),
        "supplier_rfqs",
        "supplier_rfq_quotes",
        ["awarded_quote_id"],
        ["id"],
        ondelete="RESTRICT",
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
    # What was recorded about supplier RFQs goes with them.
    for table in (*SUBJECT_TABLES, *NULLABLE_SUBJECT_TABLES):
        _unforced(table, f"DELETE FROM {table} WHERE subject_type = '{NEW_SUBJECT}'")
        _set_subjects(table, [s for s in _subjects(table) if s != NEW_SUBJECT])
    _unforced("tasks", f"DELETE FROM tasks WHERE record_type = '{NEW_SUBJECT}'")

    op.drop_constraint(
        op.f("fk_supplier_rfqs_awarded_quote_id_supplier_rfq_quotes"),
        "supplier_rfqs",
        type_="foreignkey",
    )
    op.drop_index(op.f("ix_supplier_rfq_quotes_supplier_id"), table_name="supplier_rfq_quotes")
    op.drop_index(op.f("ix_supplier_rfq_quotes_rfq_id"), table_name="supplier_rfq_quotes")
    op.drop_index(op.f("ix_supplier_rfq_quotes_tenant_id"), table_name="supplier_rfq_quotes")
    op.drop_table("supplier_rfq_quotes")

    op.execute("DROP TRIGGER trg_supplier_rfqs_entity ON supplier_rfqs")
    op.drop_index("ix_supplier_rfqs_created", table_name="supplier_rfqs")
    op.drop_index("ix_supplier_rfqs_status", table_name="supplier_rfqs")
    op.drop_index("uq_supplier_rfqs_tenant_ref", table_name="supplier_rfqs")
    op.drop_index(op.f("ix_supplier_rfqs_purchase_order_id"), table_name="supplier_rfqs")
    op.drop_index(op.f("ix_supplier_rfqs_product_id"), table_name="supplier_rfqs")
    op.drop_index(op.f("ix_supplier_rfqs_entity_id"), table_name="supplier_rfqs")
    op.drop_index(op.f("ix_supplier_rfqs_tenant_id"), table_name="supplier_rfqs")
    op.drop_table("supplier_rfqs")
