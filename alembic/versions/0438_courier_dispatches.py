"""courier dispatches: original documents sent by courier, with AWB, contents and dates

Revision ID: 0438
Revises: 0731
Create Date: 2026-12-10

Written by hand (ADR 0357, ticket #300; the ticket's `down_revision` 0437 is today's head 0701).

- New tenant table (forced RLS): `courier_dispatches` (shipment, optional document set, courier,
  AWB, recipient, contents as validated jsonb, status, sent and delivered times, note; versioned
  and archivable). Entity scope follows the shipment (ADR 0130), enforced by the repository's
  join, as for document sets.

Reversible: the downgrade drops the table.
"""

from __future__ import annotations

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects import postgresql

from app.db.rls import tenant_rls_sql

revision: str = "0438"
down_revision: str | None = "0731"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None

TABLE = "courier_dispatches"
COURIERS = "'dhl', 'fedex', 'ups', 'aramex', 'tnt', 'bluedart', 'other'"
STATUSES = "'prepared', 'sent', 'delivered', 'returned'"


def upgrade() -> None:
    op.create_table(
        TABLE,
        sa.Column("shipment_id", sa.Uuid(), nullable=False),
        sa.Column("document_set_id", sa.Uuid(), nullable=True),
        sa.Column("courier", sa.String(length=12), nullable=False),
        sa.Column("courier_name", sa.String(length=80), nullable=True),
        sa.Column("awb", sa.String(length=40), nullable=False),
        sa.Column("recipient_party_id", sa.Uuid(), nullable=True),
        sa.Column("recipient_name", sa.String(length=200), nullable=False),
        sa.Column("recipient_country", sa.CHAR(length=2), nullable=False),
        sa.Column("contents", postgresql.JSONB(astext_type=sa.Text()), nullable=False),
        sa.Column("status", sa.String(length=10), nullable=False),
        sa.Column("sent_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("delivered_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("note", sa.Text(), nullable=True),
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
        sa.CheckConstraint(
            f"courier IN ({COURIERS})", name=op.f("ck_courier_dispatches_courier_valid")
        ),
        sa.CheckConstraint(
            f"status IN ({STATUSES})", name=op.f("ck_courier_dispatches_status_valid")
        ),
        sa.CheckConstraint("version >= 1", name=op.f("ck_courier_dispatches_version_positive")),
        sa.ForeignKeyConstraint(
            ["shipment_id"],
            ["shipments.id"],
            name=op.f("fk_courier_dispatches_shipment_id_shipments"),
            ondelete="RESTRICT",
        ),
        sa.ForeignKeyConstraint(
            ["document_set_id"],
            ["document_sets.id"],
            name=op.f("fk_courier_dispatches_document_set_id_document_sets"),
            ondelete="RESTRICT",
        ),
        sa.ForeignKeyConstraint(
            ["recipient_party_id"],
            ["parties.id"],
            name=op.f("fk_courier_dispatches_recipient_party_id_parties"),
            ondelete="RESTRICT",
        ),
        sa.PrimaryKeyConstraint("id", name=op.f("pk_courier_dispatches")),
    )
    op.create_index(op.f("ix_courier_dispatches_tenant_id"), TABLE, ["tenant_id"], unique=False)
    op.create_index(
        op.f("ix_courier_dispatches_document_set_id"), TABLE, ["document_set_id"], unique=False
    )
    op.create_index(
        op.f("ix_courier_dispatches_recipient_party_id"),
        TABLE,
        ["recipient_party_id"],
        unique=False,
    )
    op.create_index(
        "ix_courier_dispatches_shipment",
        TABLE,
        ["tenant_id", "shipment_id", "created_at", "id"],
        unique=False,
    )
    for stmt in tenant_rls_sql(TABLE):
        op.execute(stmt)


def downgrade() -> None:
    op.drop_index("ix_courier_dispatches_shipment", table_name=TABLE)
    op.drop_index(op.f("ix_courier_dispatches_recipient_party_id"), table_name=TABLE)
    op.drop_index(op.f("ix_courier_dispatches_document_set_id"), table_name=TABLE)
    op.drop_index(op.f("ix_courier_dispatches_tenant_id"), table_name=TABLE)
    op.drop_table(TABLE)
