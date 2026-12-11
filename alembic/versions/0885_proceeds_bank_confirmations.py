"""proceeds bank confirmations: the bank's own view of an export shipping bill

Revision ID: 0885
Revises: 0876
Create Date: 2026-12-12

Written by hand (ticket #884, ADR 0375 "Bank confirmation (#884)").

- New tenant table `proceeds_bank_confirmations` (forced RLS): one current confirmation per
  shipping bill (unique on tenant and declaration), recorded by a person: the bank shows the bill
  `open` or `closed`, the date they checked and a note. Versioned (`If-Match`), replaced in
  place; history is the audit log. Entity-scoped: `entity_id` is the declaration's (the service
  sets it; the `set_entity_id` trigger fills it from the declaration when an insert gives none).

Reversible: the downgrade drops the trigger and the table. No shared table is changed.
"""

from __future__ import annotations

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

from app.db.rls import tenant_rls_sql

revision: str = "0885"
down_revision: str | None = "0876"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None

TABLE = "proceeds_bank_confirmations"
TRIGGER = "trg_proceeds_bank_confirmations_entity"


def _fk(column: str, target: str) -> sa.ForeignKeyConstraint:
    return sa.ForeignKeyConstraint(
        [column], [f"{target}.id"], name=op.f(f"fk_{TABLE}_{column}_{target}"), ondelete="RESTRICT"
    )


def upgrade() -> None:
    op.create_table(
        TABLE,
        sa.Column("customs_declaration_id", sa.Uuid(), nullable=False),
        sa.Column("bank_status", sa.String(length=8), nullable=False),
        sa.Column("confirmed_on", sa.Date(), nullable=False),
        sa.Column("note", sa.String(length=500), nullable=True),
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
        sa.Column("version", sa.Integer(), nullable=False),
        sa.CheckConstraint(
            "bank_status IN ('open', 'closed')", name=op.f(f"ck_{TABLE}_bank_status_valid")
        ),
        _fk("customs_declaration_id", "customs_declarations"),
        _fk("entity_id", "legal_entities"),
        sa.PrimaryKeyConstraint("id", name=op.f(f"pk_{TABLE}")),
    )
    for column in ("entity_id", "tenant_id"):
        op.create_index(op.f(f"ix_{TABLE}_{column}"), TABLE, [column])
    op.create_index(
        "uq_proceeds_bank_confirmations_declaration",
        TABLE,
        ["tenant_id", "customs_declaration_id"],
        unique=True,
    )
    # The declaration's entity (ADR 0130 §2) when an insert gives none.
    op.execute(
        f"CREATE TRIGGER {TRIGGER} BEFORE INSERT ON {TABLE} FOR EACH ROW EXECUTE FUNCTION"
        " set_entity_id('customs_declarations', 'customs_declaration_id')"
    )
    for statement in tenant_rls_sql(TABLE):
        op.execute(statement)


def downgrade() -> None:
    op.execute(f"DROP TRIGGER IF EXISTS {TRIGGER} ON {TABLE}")
    op.drop_index("uq_proceeds_bank_confirmations_declaration", table_name=TABLE)
    for column in ("entity_id", "tenant_id"):
        op.drop_index(op.f(f"ix_{TABLE}_{column}"), table_name=TABLE)
    op.drop_table(TABLE)
