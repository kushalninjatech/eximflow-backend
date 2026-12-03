"""forward contracts: contracts, their utilisations and rollovers

Revision ID: 0461
Revises: 0075
Create Date: 2026-12-03

Written by hand (ADR 0373).

- New tenant tables (forced RLS): `fx_contracts` (a forward contract booked with a bank, recorded
  only), `fx_contract_utilisations` and `fx_contract_rollovers` (written by the utilisation and
  rollover work; created here so the contract's read carries them from day one).
- Record subjects gain `fx_contract` on comments, file links, interactions, outbound messages,
  message templates and desk cases. The subject CHECKs are read from the catalog and extended, so
  this composes with other migrations that add subjects in either order; the downgrade removes only
  this value.

FORCE ROW LEVEL SECURITY hides rows even from the owner, so the downgrade's clean-up lifts it for
its statements inside this migration's transaction and puts it back.
"""

from __future__ import annotations

import re
from collections.abc import Sequence
from typing import Any

import sqlalchemy as sa
from alembic import op

from app.db.rls import tenant_rls_sql

revision: str = "0461"
down_revision: str | None = "0075"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None

NEW_TABLES = ("fx_contracts", "fx_contract_utilisations", "fx_contract_rollovers")
NEW_SUBJECT = "fx_contract"
SUBJECT_TABLES = ("comments", "file_links", "interactions", "outbound_messages", "desk_cases")
# Tables whose subject is optional (message templates).
NULLABLE_SUBJECT_TABLES = ("message_templates",)
MATURITY_TIMER = "fx_contract.maturity"
MONEY = sa.Numeric(precision=18, scale=4)
RATE = sa.Numeric(precision=18, scale=6)
STATUSES = ("booked", "partly_utilised", "utilised", "rolled_over", "cancelled", "expired")


def _created() -> list[sa.Column[Any]]:
    return [
        sa.Column(
            "created_at",
            sa.DateTime(timezone=True),
            server_default=sa.text("now()"),
            nullable=False,
        ),
        sa.Column("created_by", sa.Uuid(), nullable=True),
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
    # ---------------------------------------------------------------- contracts
    statuses = ", ".join(f"'{s}'" for s in STATUSES)
    op.create_table(
        "fx_contracts",
        sa.Column("ref", sa.String(length=32), nullable=False),
        sa.Column("bank_name", sa.String(length=200), nullable=False),
        sa.Column("bank_party_id", sa.Uuid(), nullable=True),
        sa.Column("bank_ref", sa.String(length=64), nullable=True),
        sa.Column("base", sa.String(length=3), nullable=False),
        sa.Column("quote", sa.String(length=3), nullable=False),
        sa.Column("amount", MONEY, nullable=False),
        sa.Column("rate", RATE, nullable=False),
        sa.Column("booked_on", sa.Date(), nullable=False),
        sa.Column("maturity_date", sa.Date(), nullable=False),
        sa.Column("utilised_amount", MONEY, server_default=sa.text("0"), nullable=False),
        sa.Column("balance_amount", MONEY, nullable=False),
        sa.Column("status", sa.String(length=16), nullable=False),
        sa.Column("cancelled_on", sa.Date(), nullable=True),
        sa.Column("cancel_reason", sa.String(length=500), nullable=True),
        sa.Column("cancel_spot_rate", RATE, nullable=True),
        sa.Column("gain_loss", MONEY, server_default=sa.text("0"), nullable=False),
        sa.Column("notes", sa.Text(), nullable=True),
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
        sa.CheckConstraint(f"status IN ({statuses})", name=op.f("ck_fx_contracts_status_valid")),
        sa.CheckConstraint("base ~ '^[A-Z]{3}$'", name=op.f("ck_fx_contracts_base_format")),
        sa.CheckConstraint("quote ~ '^[A-Z]{3}$'", name=op.f("ck_fx_contracts_quote_format")),
        sa.CheckConstraint("base <> quote", name=op.f("ck_fx_contracts_base_not_quote")),
        sa.CheckConstraint("amount > 0", name=op.f("ck_fx_contracts_amount_positive")),
        sa.CheckConstraint("rate > 0", name=op.f("ck_fx_contracts_rate_positive")),
        sa.CheckConstraint(
            "maturity_date >= booked_on", name=op.f("ck_fx_contracts_maturity_after_booking")
        ),
        sa.CheckConstraint(
            "utilised_amount >= 0 AND utilised_amount <= amount",
            name=op.f("ck_fx_contracts_utilised_range"),
        ),
        sa.CheckConstraint(
            "balance_amount >= 0 AND balance_amount <= amount",
            name=op.f("ck_fx_contracts_balance_range"),
        ),
        sa.CheckConstraint(
            "cancel_spot_rate IS NULL OR cancel_spot_rate > 0",
            name=op.f("ck_fx_contracts_cancel_spot_rate_positive"),
        ),
        sa.CheckConstraint(
            "status <> 'cancelled' OR (cancelled_on IS NOT NULL AND cancel_reason IS NOT NULL"
            " AND cancel_spot_rate IS NOT NULL)",
            name=op.f("ck_fx_contracts_cancel_complete"),
        ),
        sa.ForeignKeyConstraint(
            ["bank_party_id"],
            ["parties.id"],
            name=op.f("fk_fx_contracts_bank_party_id_parties"),
            ondelete="RESTRICT",
        ),
        sa.PrimaryKeyConstraint("id", name=op.f("pk_fx_contracts")),
    )
    op.create_index(op.f("ix_fx_contracts_tenant_id"), "fx_contracts", ["tenant_id"])
    op.create_index(op.f("ix_fx_contracts_bank_party_id"), "fx_contracts", ["bank_party_id"])
    op.create_index("uq_fx_contracts_tenant_ref", "fx_contracts", ["tenant_id", "ref"], unique=True)
    op.create_index(
        "ix_fx_contracts_status", "fx_contracts", ["tenant_id", "status", "maturity_date"]
    )
    op.create_index(
        "ix_fx_contracts_booked", "fx_contracts", ["tenant_id", "booked_on", "created_at"]
    )

    # ---------------------------------------------------------------- utilisations
    op.create_table(
        "fx_contract_utilisations",
        sa.Column("fx_contract_id", sa.Uuid(), nullable=False),
        sa.Column("payment_id", sa.Uuid(), nullable=True),
        sa.Column("reference", sa.String(length=64), nullable=True),
        sa.Column("amount", MONEY, nullable=False),
        sa.Column("utilised_on", sa.Date(), nullable=False),
        sa.Column("spot_rate", RATE, nullable=False),
        sa.Column("gain_loss", MONEY, nullable=False),
        *_created(),
        sa.Column("id", sa.Uuid(), nullable=False),
        sa.Column("tenant_id", sa.Uuid(), nullable=False),
        sa.CheckConstraint("amount > 0", name=op.f("ck_fx_contract_utilisations_amount_positive")),
        sa.CheckConstraint(
            "spot_rate > 0", name=op.f("ck_fx_contract_utilisations_spot_rate_positive")
        ),
        sa.ForeignKeyConstraint(
            ["fx_contract_id"],
            ["fx_contracts.id"],
            name=op.f("fk_fx_contract_utilisations_fx_contract_id_fx_contracts"),
            ondelete="RESTRICT",
        ),
        sa.ForeignKeyConstraint(
            ["payment_id"],
            ["payments_received.id"],
            name=op.f("fk_fx_contract_utilisations_payment_id_payments_received"),
            ondelete="RESTRICT",
        ),
        sa.PrimaryKeyConstraint("id", name=op.f("pk_fx_contract_utilisations")),
    )
    op.create_index(
        op.f("ix_fx_contract_utilisations_tenant_id"), "fx_contract_utilisations", ["tenant_id"]
    )
    op.create_index(
        op.f("ix_fx_contract_utilisations_payment_id"), "fx_contract_utilisations", ["payment_id"]
    )
    op.create_index(
        "ix_fx_contract_utilisations_contract",
        "fx_contract_utilisations",
        ["tenant_id", "fx_contract_id", "utilised_on"],
    )

    # ---------------------------------------------------------------- rollovers
    op.create_table(
        "fx_contract_rollovers",
        sa.Column("fx_contract_id", sa.Uuid(), nullable=False),
        sa.Column("from_maturity", sa.Date(), nullable=False),
        sa.Column("to_maturity", sa.Date(), nullable=False),
        sa.Column("from_rate", RATE, nullable=False),
        sa.Column("to_rate", RATE, nullable=False),
        sa.Column("rolled_on", sa.Date(), nullable=False),
        sa.Column("amount", MONEY, nullable=False),
        *_created(),
        sa.Column("id", sa.Uuid(), nullable=False),
        sa.Column("tenant_id", sa.Uuid(), nullable=False),
        sa.CheckConstraint(
            "to_maturity > from_maturity", name=op.f("ck_fx_contract_rollovers_later_maturity")
        ),
        sa.CheckConstraint(
            "from_rate > 0 AND to_rate > 0", name=op.f("ck_fx_contract_rollovers_rates_positive")
        ),
        sa.CheckConstraint("amount > 0", name=op.f("ck_fx_contract_rollovers_amount_positive")),
        sa.ForeignKeyConstraint(
            ["fx_contract_id"],
            ["fx_contracts.id"],
            name=op.f("fk_fx_contract_rollovers_fx_contract_id_fx_contracts"),
            ondelete="RESTRICT",
        ),
        sa.PrimaryKeyConstraint("id", name=op.f("pk_fx_contract_rollovers")),
    )
    op.create_index(
        op.f("ix_fx_contract_rollovers_tenant_id"), "fx_contract_rollovers", ["tenant_id"]
    )
    op.create_index(
        "ix_fx_contract_rollovers_contract",
        "fx_contract_rollovers",
        ["tenant_id", "fx_contract_id", "rolled_on"],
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
    # What was recorded about forward contracts goes with them.
    for table in (*SUBJECT_TABLES, *NULLABLE_SUBJECT_TABLES):
        _unforced(table, f"DELETE FROM {table} WHERE subject_type = '{NEW_SUBJECT}'")
        _set_subjects(table, [s for s in _subjects(table) if s != NEW_SUBJECT])
    _unforced("tasks", f"DELETE FROM tasks WHERE record_type = '{NEW_SUBJECT}'")
    _unforced("timers", f"DELETE FROM timers WHERE kind = '{MATURITY_TIMER}'")

    op.drop_index("ix_fx_contract_rollovers_contract", table_name="fx_contract_rollovers")
    op.drop_index(op.f("ix_fx_contract_rollovers_tenant_id"), table_name="fx_contract_rollovers")
    op.drop_table("fx_contract_rollovers")

    op.drop_index("ix_fx_contract_utilisations_contract", table_name="fx_contract_utilisations")
    op.drop_index(
        op.f("ix_fx_contract_utilisations_payment_id"), table_name="fx_contract_utilisations"
    )
    op.drop_index(
        op.f("ix_fx_contract_utilisations_tenant_id"), table_name="fx_contract_utilisations"
    )
    op.drop_table("fx_contract_utilisations")

    op.drop_index("ix_fx_contracts_booked", table_name="fx_contracts")
    op.drop_index("ix_fx_contracts_status", table_name="fx_contracts")
    op.drop_index("uq_fx_contracts_tenant_ref", table_name="fx_contracts")
    op.drop_index(op.f("ix_fx_contracts_bank_party_id"), table_name="fx_contracts")
    op.drop_index(op.f("ix_fx_contracts_tenant_id"), table_name="fx_contracts")
    op.drop_table("fx_contracts")
