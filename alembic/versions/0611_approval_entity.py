"""approvals: the legal entity of the record an approval is about (ADR 0130 §3, #631)

Revision ID: 0611
Revises: 0701
Create Date: 2026-12-10

Written by hand.

`approvals.entity_id` is nullable: NULL means the approval belongs to no entity (a rule, a memory,
a party's bank details, a setting) and every member allowed to see approvals sees it. It is not
`EntityScopedMixin` (no NOT NULL, no `set_entity_id()` trigger), so a workspace-level approval is
never put in the default entity. The application fills it when an approval is proposed.

The backfill runs in the order `ApprovalService.propose` uses, each `UPDATE ... WHERE entity_id IS
NULL` (first match wins): a desk case (the case's entity); typed subjects (their table's entity); a
discrepancy (its shipment's); a document (its shipment, else sales order, else purchase order, else
quotation); a message thread (its shipment, else order); untyped subjects of every other kind with an entity
(frozen below as (subject_type, table) pairs); Purser's drafted quotations (the workspace default);
everything else stays NULL.

FORCE ROW LEVEL SECURITY hides rows even from the owner, so the backfill lifts it on every table
it reads or writes, inside this migration's transaction, and puts it back. The downgrade drops the
foreign key, index and column, and deletes no rows.
"""

from __future__ import annotations

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

revision: str = "0611"
down_revision: str | None = "0701"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None

TABLE = "approvals"
# Generated typed-subject columns (ADR 0040) whose table carries an entity.
TYPED = (
    ("subject_shipment_id", "shipments"),
    ("subject_quotation_id", "quotations"),
    ("subject_sales_order_id", "sales_orders"),
    ("subject_purchase_order_id", "purchase_orders"),
)
# A document's links, in the order that decides its entity.
DOCUMENT_LINKS = (
    ("shipment_id", "shipments"),
    ("sales_order_id", "sales_orders"),
    ("purchase_order_id", "purchase_orders"),
    ("quotation_id", "quotations"),
)
# A message thread's links, in order.
THREAD_LINKS = (
    ("shipment_id", "shipments"),
    ("order_id", "sales_orders"),
)
# Other subject kinds whose table has `entity_id` (app.repositories.subjects.KINDS on 2026-12-10).
UNTYPED = (
    ("requirement", "requirements"),
    ("letter_of_credit", "letters_of_credit"),
    ("invoice", "invoices"),
    ("payment", "payments_received"),
    ("company_registration", "company_registrations"),
    ("invoice_note", "invoice_notes"),
    ("inward_remittance", "inward_remittances"),
    ("customs_declaration", "customs_declarations"),
    ("bank_submission", "bank_submissions"),
    ("outgoing_payment", "outgoing_payments"),
    ("sample", "samples"),
    ("goods_receipt", "goods_receipts"),
    ("lot", "lots"),
    ("vendor_bill", "vendor_bills"),
    ("supplier_rfq", "supplier_rfqs"),
    ("case", "cases"),
    ("bank_guarantee", "bank_guarantees"),
    ("return", "returns"),
    ("job_work_order", "job_work_orders"),
)


def _unforced(tables: Sequence[str], *statements: str) -> None:
    """Statements over every tenant's rows: FORCE RLS hides them even from the owner, so it is
    lifted for these statements, inside the migration's transaction."""
    for table in tables:
        op.execute(f"ALTER TABLE {table} NO FORCE ROW LEVEL SECURITY")
    for statement in statements:
        op.execute(statement)
    for table in tables:
        op.execute(f"ALTER TABLE {table} FORCE ROW LEVEL SECURITY")


def _first_link(alias: str, links: Sequence[tuple[str, str]]) -> str:
    """COALESCE over the linked records' entities, in the links' order."""
    parts = [
        f"(SELECT l.entity_id FROM {table} AS l WHERE l.id = {alias}.{column})"
        for column, table in links
    ]
    return "COALESCE(" + ", ".join(parts) + ")"


def _statements() -> list[str]:
    # A desk case's approval takes the case's entity first, as `ApprovalService.propose` does.
    out = [
        f"UPDATE {TABLE} AS a SET entity_id = c.entity_id FROM desk_cases AS c "
        "WHERE c.id = a.desk_case_id AND a.entity_id IS NULL"
    ]
    out.extend(
        f"UPDATE {TABLE} AS a SET entity_id = r.entity_id FROM {table} AS r "
        f"WHERE r.id = a.{column} AND a.entity_id IS NULL"
        for column, table in TYPED
    )
    out.append(
        f"UPDATE {TABLE} AS a SET entity_id = s.entity_id "
        "FROM discrepancies AS d JOIN shipments AS s ON s.id = d.shipment_id "
        "WHERE d.id = a.subject_discrepancy_id AND a.entity_id IS NULL"
    )
    out.append(
        f"UPDATE {TABLE} AS a SET entity_id = {_first_link('d', DOCUMENT_LINKS)} "
        "FROM documents AS d WHERE d.id = a.subject_document_id AND a.entity_id IS NULL"
    )
    out.append(
        f"UPDATE {TABLE} AS a SET entity_id = {_first_link('t', THREAD_LINKS)} "
        "FROM message_threads AS t WHERE a.subject_type = 'message_thread' "
        "AND t.id = a.subject_id AND t.tenant_id = a.tenant_id AND a.entity_id IS NULL"
    )
    out.extend(
        f"UPDATE {TABLE} AS a SET entity_id = r.entity_id FROM {table} AS r "
        f"WHERE a.subject_type = '{kind}' AND r.id = a.subject_id "
        "AND r.tenant_id = a.tenant_id AND a.entity_id IS NULL"
        for kind, table in UNTYPED
    )
    # Purser's drafted quotations belong to an entity (#631 Decision 4): the workspace default,
    # created from the tenants row if it has none yet.
    out.append(
        f"UPDATE {TABLE} SET entity_id = default_legal_entity(tenant_id) "
        "WHERE action_type = 'change_buyer_commitment' "
        "AND payload->>'document_kind' = 'quotation' AND entity_id IS NULL"
    )
    return out


def _tables() -> list[str]:
    tables = [
        TABLE,
        "legal_entities",
        "discrepancies",
        "documents",
        "message_threads",
        "desk_cases",
        *(t for _, t in TYPED),
        *(t for _, t in UNTYPED),
    ]
    return list(dict.fromkeys(tables))


def upgrade() -> None:
    op.add_column(TABLE, sa.Column("entity_id", sa.Uuid(), nullable=True))
    _unforced(_tables(), *_statements())
    op.create_index(op.f("ix_approvals_entity_id"), TABLE, ["entity_id"], unique=False)
    op.create_foreign_key(
        op.f("fk_approvals_entity_id_legal_entities"),
        TABLE,
        "legal_entities",
        ["entity_id"],
        ["id"],
        ondelete="RESTRICT",
    )


def downgrade() -> None:
    op.drop_constraint(op.f("fk_approvals_entity_id_legal_entities"), TABLE, type_="foreignkey")
    op.drop_index(op.f("ix_approvals_entity_id"), table_name=TABLE)
    op.drop_column(TABLE, "entity_id")
