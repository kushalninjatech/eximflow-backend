"""bank charge tariffs; money at risk kinds refund_held and bank_overcharge

Revision ID: 0874
Revises: 0851
Create Date: 2026-12-11

Written by hand (ticket #672, ADR 0701 section "#672 refunds held and bank charges").

- New tenant table `bank_charge_tariffs` (forced RLS): what a bank agreed to deduct from an inward
  remittance on one company bank account, in one currency, from a date (flat and/or percent with
  min/max, plus tax). Entity-scoped: `entity_id` is set from the bank account by the
  `set_entity_id` trigger (ADR 0130). One live tariff per account, currency and start date.
- `money_at_risk_items.kind` CHECK is rebuilt from its live definition with `refund_held` and
  `bank_overcharge` added.

The ticket reserved 0813; the orchestrator moved it to 0874. The chain is by `down_revision`.

Downgrade deletes the `money_at_risk_items` rows of the two kinds (bookkeeping only; the next
snapshot rebuilds them), rebuilds the CHECK without them and drops the table.
"""

from __future__ import annotations

import re
from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

from app.db.rls import tenant_rls_sql

revision: str = "0874"
down_revision: str | None = "0851"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None

TABLE = "bank_charge_tariffs"
ITEMS = "money_at_risk_items"
KIND_CHECK = "ck_money_at_risk_items_kind_valid"
NEW_KINDS = ("refund_held", "bank_overcharge")
MONEY = sa.Numeric(18, 4)


def _ck(name: str, sql: str) -> sa.CheckConstraint:
    return sa.CheckConstraint(sql, name=op.f(f"ck_{TABLE}_{name}"))


def _fk(column: str, target: str) -> sa.ForeignKeyConstraint:
    return sa.ForeignKeyConstraint(
        [column], [f"{target}.id"], name=op.f(f"fk_{TABLE}_{column}_{target}"), ondelete="RESTRICT"
    )


def _kinds() -> list[str]:
    """The values the kind CHECK allows today, read from the catalog."""
    definition = (
        op.get_bind()
        .execute(
            sa.text(
                "SELECT pg_get_constraintdef(c.oid) FROM pg_constraint c"
                " WHERE c.conrelid = CAST(:table AS regclass) AND c.conname = :name"
            ),
            {"table": ITEMS, "name": KIND_CHECK},
        )
        .scalar_one()
    )
    return list(dict.fromkeys(re.findall(r"'([a-z_]+)'", str(definition))))


def _set_kinds(values: Sequence[str]) -> None:
    listed = ", ".join(f"'{v}'" for v in values)
    op.execute(f"ALTER TABLE {ITEMS} DROP CONSTRAINT {KIND_CHECK}")
    op.execute(f"ALTER TABLE {ITEMS} ADD CONSTRAINT {KIND_CHECK} CHECK (kind IN ({listed}))")


def upgrade() -> None:
    op.create_table(
        TABLE,
        sa.Column("bank_account_id", sa.Uuid(), nullable=False),
        sa.Column("currency", sa.String(length=3), nullable=False),
        sa.Column("flat_amount", MONEY, server_default=sa.text("0"), nullable=False),
        sa.Column("percent", sa.Numeric(7, 4), nullable=True),
        sa.Column("min_amount", MONEY, nullable=True),
        sa.Column("max_amount", MONEY, nullable=True),
        sa.Column("tax_percent", sa.Numeric(5, 2), server_default=sa.text("0"), nullable=False),
        sa.Column("effective_from", sa.Date(), nullable=False),
        sa.Column("notes", sa.Text(), nullable=True),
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
        _ck("currency_format", "currency ~ '^[A-Z]{3}$'"),
        _ck("flat_amount_non_negative", "flat_amount >= 0"),
        _ck("percent_range", "percent IS NULL OR (percent >= 0 AND percent <= 100)"),
        _ck("min_amount_non_negative", "min_amount IS NULL OR min_amount >= 0"),
        _ck("max_amount_non_negative", "max_amount IS NULL OR max_amount >= 0"),
        _ck(
            "min_not_above_max",
            "min_amount IS NULL OR max_amount IS NULL OR min_amount <= max_amount",
        ),
        _ck("tax_percent_range", "tax_percent >= 0 AND tax_percent <= 100"),
        _fk("bank_account_id", "company_bank_accounts"),
        _fk("entity_id", "legal_entities"),
        sa.PrimaryKeyConstraint("id", name=op.f(f"pk_{TABLE}")),
    )
    for column in ("bank_account_id", "entity_id", "tenant_id"):
        op.create_index(op.f(f"ix_{TABLE}_{column}"), TABLE, [column])
    op.create_index(
        "uq_bank_charge_tariffs_account_currency_from",
        TABLE,
        ["tenant_id", "bank_account_id", "currency", "effective_from"],
        unique=True,
        postgresql_where=sa.text("archived_at IS NULL"),
    )
    # The entity of the bank account (ADR 0130 §2), as migration 0746 does for component demands.
    op.execute(
        f"CREATE TRIGGER trg_bank_charge_tariffs_entity BEFORE INSERT ON {TABLE} "
        "FOR EACH ROW EXECUTE FUNCTION set_entity_id('company_bank_accounts', 'bank_account_id')"
    )
    for statement in tenant_rls_sql(TABLE):
        op.execute(statement)

    kinds = _kinds()
    _set_kinds([*kinds, *(k for k in NEW_KINDS if k not in kinds)])


def downgrade() -> None:
    # FORCE RLS hides every tenant's rows even from the owner: lift it for the delete, inside the
    # migration's transaction.
    op.execute(f"ALTER TABLE {ITEMS} NO FORCE ROW LEVEL SECURITY")
    listed = ", ".join(f"'{k}'" for k in NEW_KINDS)
    op.execute(f"DELETE FROM {ITEMS} WHERE kind IN ({listed})")
    op.execute(f"ALTER TABLE {ITEMS} FORCE ROW LEVEL SECURITY")
    _set_kinds([k for k in _kinds() if k not in NEW_KINDS])

    op.execute(f"DROP TRIGGER IF EXISTS trg_bank_charge_tariffs_entity ON {TABLE}")
    op.drop_index("uq_bank_charge_tariffs_account_currency_from", table_name=TABLE)
    for column in ("bank_account_id", "entity_id", "tenant_id"):
        op.drop_index(op.f(f"ix_{TABLE}_{column}"), table_name=TABLE)
    op.drop_table(TABLE)
