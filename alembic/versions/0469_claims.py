"""claims: the claims register and each claim's timeline

Revision ID: 0469
Revises: 0464
Create Date: 2026-12-03

Written by hand (ADR 0378).

`down_revision` is "0464", not the "0075" the ticket reserved: "0075" was the head when the ticket
was written, and the chain has moved on since; the branch was re-chained onto "0464" (#283) when it
joined the merge train, so the chain keeps one head (ADR 0006).

- New tenant tables (forced RLS): `claims` (a claim received from a buyer or filed with an insurer,
  a carrier or a supplier) and `claim_events` (the claim's own timeline).
- Record subjects gain `claim` on comments, file links, interactions, outbound messages, message
  templates and desk cases. The subject CHECKs are read from the catalog and extended, so this
  composes with other migrations that add subjects in either order; the downgrade removes only
  this value.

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

revision: str = "0469"
down_revision: str | None = "0464"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None

NEW_TABLES = ("claims", "claim_events")
NEW_SUBJECT = "claim"
SUBJECT_TABLES = ("comments", "file_links", "interactions", "outbound_messages", "desk_cases")
# Tables whose subject is optional (message templates).
NULLABLE_SUBJECT_TABLES = ("message_templates",)
TIME_BAR_TIMER = "claim.time_bar"
MONEY = sa.Numeric(precision=18, scale=4)
RATE = sa.Numeric(precision=18, scale=6)

KINDS = ("quality", "quantity", "transit_damage", "credit_insurance", "other")
DIRECTIONS = ("received", "filed")
ROLES = ("buyer", "insurer", "carrier", "supplier", "other")
STATUSES = (
    "draft",
    "lodged",
    "surveying",
    "negotiating",
    "agreed",
    "settled",
    "rejected",
    "withdrawn",
)
ROOT_CAUSES = (
    "packing",
    "production",
    "raw_material",
    "handling_in_transit",
    "carrier",
    "documentation",
    "buyer_side",
    "weather",
    "insolvency",
    "protracted_default",
    "unknown",
)
EVENT_KINDS = ("created", "status", "survey", "evidence", "settlement", "recovery", "edit")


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
    # ---------------------------------------------------------------- claims
    op.create_table(
        "claims",
        sa.Column("ref", sa.String(length=32), nullable=False),
        sa.Column("kind", sa.String(length=24), nullable=False),
        sa.Column("direction", sa.String(length=8), nullable=False),
        sa.Column("status", sa.String(length=16), nullable=False),
        sa.Column("title", sa.String(length=200), nullable=False),
        sa.Column("counterparty_party_id", sa.Uuid(), nullable=True),
        sa.Column("counterparty_name", sa.String(length=300), nullable=False),
        sa.Column("counterparty_country", sa.String(length=2), nullable=True),
        sa.Column("counterparty_role", sa.String(length=16), nullable=False),
        sa.Column("shipment_id", sa.Uuid(), nullable=True),
        sa.Column("sales_order_id", sa.Uuid(), nullable=True),
        sa.Column("invoice_id", sa.Uuid(), nullable=True),
        sa.Column("policy_id", sa.Uuid(), nullable=True),
        sa.Column("currency", sa.String(length=3), nullable=False),
        sa.Column("claimed_amount", MONEY, nullable=False),
        sa.Column("assessed_amount", MONEY, nullable=True),
        sa.Column("agreed_amount", MONEY, nullable=True),
        sa.Column("fx_rate", RATE, nullable=True),
        sa.Column("incident_date", sa.Date(), nullable=True),
        sa.Column("discovered_on", sa.Date(), nullable=True),
        sa.Column("notified_on", sa.Date(), nullable=True),
        sa.Column("due_date", sa.Date(), nullable=True),
        sa.Column("notice_due_on", sa.Date(), nullable=True),
        sa.Column("suit_due_on", sa.Date(), nullable=True),
        sa.Column("description", sa.Text(), nullable=True),
        sa.Column("quantity_affected", MONEY, nullable=True),
        sa.Column("quantity_unit", sa.String(length=16), nullable=True),
        sa.Column("root_cause", sa.String(length=24), nullable=True),
        sa.Column("corrective_action", sa.Text(), nullable=True),
        sa.Column("survey", postgresql.JSONB(astext_type=sa.Text()), nullable=True),
        sa.Column("owner_id", sa.Uuid(), nullable=True),
        sa.Column("rejection_reason", sa.String(length=500), nullable=True),
        sa.Column("withdrawal_reason", sa.String(length=500), nullable=True),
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
        sa.CheckConstraint(_in("kind", KINDS), name=op.f("ck_claims_kind_valid")),
        sa.CheckConstraint(_in("direction", DIRECTIONS), name=op.f("ck_claims_direction_valid")),
        sa.CheckConstraint(_in("status", STATUSES), name=op.f("ck_claims_status_valid")),
        sa.CheckConstraint(
            _in("counterparty_role", ROLES), name=op.f("ck_claims_counterparty_role_valid")
        ),
        sa.CheckConstraint(
            _in("root_cause", ROOT_CAUSES, nullable=True), name=op.f("ck_claims_root_cause_valid")
        ),
        sa.CheckConstraint(
            "direction = 'filed' OR kind NOT IN ('transit_damage', 'credit_insurance')",
            name=op.f("ck_claims_filed_only_kinds"),
        ),
        sa.CheckConstraint("currency ~ '^[A-Z]{3}$'", name=op.f("ck_claims_currency_format")),
        sa.CheckConstraint(
            "counterparty_country IS NULL OR counterparty_country ~ '^[A-Z]{2}$'",
            name=op.f("ck_claims_counterparty_country_format"),
        ),
        sa.CheckConstraint("claimed_amount > 0", name=op.f("ck_claims_claimed_positive")),
        sa.CheckConstraint(
            "assessed_amount IS NULL OR assessed_amount >= 0",
            name=op.f("ck_claims_assessed_not_negative"),
        ),
        sa.CheckConstraint(
            "agreed_amount IS NULL OR agreed_amount >= 0",
            name=op.f("ck_claims_agreed_not_negative"),
        ),
        sa.CheckConstraint(
            "fx_rate IS NULL OR fx_rate > 0", name=op.f("ck_claims_fx_rate_positive")
        ),
        sa.CheckConstraint(
            "quantity_affected IS NULL OR quantity_affected > 0",
            name=op.f("ck_claims_quantity_positive"),
        ),
        sa.CheckConstraint(
            "(quantity_affected IS NULL) = (quantity_unit IS NULL)",
            name=op.f("ck_claims_quantity_has_unit"),
        ),
        sa.CheckConstraint(
            "status <> 'rejected' OR rejection_reason IS NOT NULL",
            name=op.f("ck_claims_rejected_has_reason"),
        ),
        sa.CheckConstraint(
            "status <> 'withdrawn' OR withdrawal_reason IS NOT NULL",
            name=op.f("ck_claims_withdrawn_has_reason"),
        ),
        sa.ForeignKeyConstraint(
            ["counterparty_party_id"],
            ["parties.id"],
            name=op.f("fk_claims_counterparty_party_id_parties"),
            ondelete="RESTRICT",
        ),
        sa.ForeignKeyConstraint(
            ["shipment_id"],
            ["shipments.id"],
            name=op.f("fk_claims_shipment_id_shipments"),
            ondelete="RESTRICT",
        ),
        sa.ForeignKeyConstraint(
            ["sales_order_id"],
            ["sales_orders.id"],
            name=op.f("fk_claims_sales_order_id_sales_orders"),
            ondelete="RESTRICT",
        ),
        sa.ForeignKeyConstraint(
            ["invoice_id"],
            ["invoices.id"],
            name=op.f("fk_claims_invoice_id_invoices"),
            ondelete="RESTRICT",
        ),
        sa.ForeignKeyConstraint(
            ["owner_id"],
            ["users.id"],
            name=op.f("fk_claims_owner_id_users"),
            ondelete="RESTRICT",
        ),
        sa.PrimaryKeyConstraint("id", name=op.f("pk_claims")),
    )
    op.create_index(op.f("ix_claims_tenant_id"), "claims", ["tenant_id"])
    for column in ("counterparty_party_id", "shipment_id", "sales_order_id", "invoice_id"):
        op.create_index(op.f(f"ix_claims_{column}"), "claims", [column])
    op.create_index(op.f("ix_claims_owner_id"), "claims", ["owner_id"])
    op.create_index("uq_claims_tenant_ref", "claims", ["tenant_id", "ref"], unique=True)
    op.create_index("ix_claims_status", "claims", ["tenant_id", "status", "created_at"])
    op.create_index("ix_claims_created", "claims", ["tenant_id", "created_at", "id"])
    op.create_index("ix_claims_policy", "claims", ["tenant_id", "policy_id"])

    # ---------------------------------------------------------------- the claim's timeline
    op.create_table(
        "claim_events",
        sa.Column("claim_id", sa.Uuid(), nullable=False),
        sa.Column(
            "at",
            sa.DateTime(timezone=True),
            server_default=sa.text("now()"),
            nullable=False,
        ),
        sa.Column("by", sa.Uuid(), nullable=True),
        sa.Column("kind", sa.String(length=16), nullable=False),
        sa.Column("from_status", sa.String(length=16), nullable=True),
        sa.Column("to_status", sa.String(length=16), nullable=True),
        sa.Column("text", sa.Text(), nullable=True),
        sa.Column("id", sa.Uuid(), nullable=False),
        sa.Column("tenant_id", sa.Uuid(), nullable=False),
        sa.CheckConstraint(_in("kind", EVENT_KINDS), name=op.f("ck_claim_events_kind_valid")),
        sa.CheckConstraint(
            _in("from_status", STATUSES, nullable=True),
            name=op.f("ck_claim_events_from_status_valid"),
        ),
        sa.CheckConstraint(
            _in("to_status", STATUSES, nullable=True),
            name=op.f("ck_claim_events_to_status_valid"),
        ),
        sa.ForeignKeyConstraint(
            ["claim_id"],
            ["claims.id"],
            name=op.f("fk_claim_events_claim_id_claims"),
            ondelete="RESTRICT",
        ),
        sa.PrimaryKeyConstraint("id", name=op.f("pk_claim_events")),
    )
    op.create_index(op.f("ix_claim_events_tenant_id"), "claim_events", ["tenant_id"])
    op.create_index("ix_claim_events_claim", "claim_events", ["tenant_id", "claim_id", "at"])

    for table in NEW_TABLES:
        for stmt in tenant_rls_sql(table):
            op.execute(stmt)

    # ---------------------------------------------------------------- record subjects
    for table in (*SUBJECT_TABLES, *NULLABLE_SUBJECT_TABLES):
        current = _subjects(table)
        if NEW_SUBJECT not in current:
            _set_subjects(table, [*current, NEW_SUBJECT])


def downgrade() -> None:
    # What was recorded about claims goes with them.
    for table in (*SUBJECT_TABLES, *NULLABLE_SUBJECT_TABLES):
        _unforced(table, f"DELETE FROM {table} WHERE subject_type = '{NEW_SUBJECT}'")
        _set_subjects(table, [s for s in _subjects(table) if s != NEW_SUBJECT])
    _unforced("tasks", f"DELETE FROM tasks WHERE record_type = '{NEW_SUBJECT}'")
    _unforced("timers", f"DELETE FROM timers WHERE kind = '{TIME_BAR_TIMER}'")

    op.drop_index("ix_claim_events_claim", table_name="claim_events")
    op.drop_index(op.f("ix_claim_events_tenant_id"), table_name="claim_events")
    op.drop_table("claim_events")

    op.drop_index("ix_claims_policy", table_name="claims")
    op.drop_index("ix_claims_created", table_name="claims")
    op.drop_index("ix_claims_status", table_name="claims")
    op.drop_index("uq_claims_tenant_ref", table_name="claims")
    op.drop_index(op.f("ix_claims_owner_id"), table_name="claims")
    for column in ("invoice_id", "sales_order_id", "shipment_id", "counterparty_party_id"):
        op.drop_index(op.f(f"ix_claims_{column}"), table_name="claims")
    op.drop_index(op.f("ix_claims_tenant_id"), table_name="claims")
    op.drop_table("claims")
