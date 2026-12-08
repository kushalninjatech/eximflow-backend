"""desk_cases: the legal entity of the case's record (ADR 0130)

Revision ID: 0602
Revises: 0597
Create Date: 2026-12-08

Written by hand.

`desk_cases` becomes entity-scoped like `shipments` or `cases`: members limited to some entities
see only the cases on those entities' records (#602). The new `entity_id` is filled from the
record for the kinds desks open on (shipment, invoice, requirement), else the workspace's default
entity (`default_legal_entity()`, which creates it from the tenants row when missing); then it is
NOT NULL with its foreign key, index and the root-record `set_entity_id()` trigger (no parent
arguments: the caller's chosen entity, else the default), exactly like `trg_cases_entity` (0531).
The application passes the record's entity on insert.

FORCE ROW LEVEL SECURITY hides rows even from the owner, so the backfill lifts it on every table
it reads or writes, inside this migration's transaction, and puts it back. The downgrade drops the
trigger, foreign key, index and column, and deletes no rows.
"""

from __future__ import annotations

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

revision: str = "0602"
down_revision: str | None = "0597"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None

TABLE = "desk_cases"
# Record kinds desks open cases on, and their tables (all entity-scoped).
RECORD_TABLES = (
    ("shipment", "shipments"),
    ("invoice", "invoices"),
    ("requirement", "requirements"),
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


def upgrade() -> None:
    op.add_column(TABLE, sa.Column("entity_id", sa.Uuid(), nullable=True))
    _unforced(
        (TABLE, "legal_entities", *(t for _, t in RECORD_TABLES)),
        *(
            f"UPDATE {TABLE} AS d SET entity_id = r.entity_id FROM {table} AS r "
            f"WHERE d.subject_type = '{kind}' AND r.id = d.subject_id "
            "AND r.tenant_id = d.tenant_id AND d.entity_id IS NULL"
            for kind, table in RECORD_TABLES
        ),
        # The workspace's default entity, created from the tenants row if it has none yet.
        f"UPDATE {TABLE} SET entity_id = default_legal_entity(tenant_id) WHERE entity_id IS NULL",
    )
    op.alter_column(TABLE, "entity_id", nullable=False)
    op.create_index(op.f("ix_desk_cases_entity_id"), TABLE, ["entity_id"], unique=False)
    op.create_foreign_key(
        op.f("fk_desk_cases_entity_id_legal_entities"),
        TABLE,
        "legal_entities",
        ["entity_id"],
        ["id"],
        ondelete="RESTRICT",
    )
    op.execute(
        "CREATE TRIGGER trg_desk_cases_entity BEFORE INSERT ON desk_cases "
        "FOR EACH ROW EXECUTE FUNCTION set_entity_id()"
    )


def downgrade() -> None:
    op.execute("DROP TRIGGER trg_desk_cases_entity ON desk_cases")
    op.drop_constraint(op.f("fk_desk_cases_entity_id_legal_entities"), TABLE, type_="foreignkey")
    op.drop_index(op.f("ix_desk_cases_entity_id"), table_name=TABLE)
    op.drop_column(TABLE, "entity_id")
