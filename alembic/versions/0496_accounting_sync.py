"""accounting sync: connections, mappings and sync items for Zoho Books, Xero and QuickBooks

Revision ID: 0496
Revises: 0468
Create Date: 2026-12-04

Written by hand (ADR 0395).

- `accounting_connections`: the workspace's books at one provider; one row per provider, at most
  one not `disconnected` per workspace (partial unique index: one ledger at a time).
  `credentials_ref` holds the field-encrypted token blob (ADR 0067).
- `accounting_mappings`: account roles, tax treatments, items and bank accounts mapped to the
  provider's records.
- `accounting_sync_items`: the push queue and sync log (idempotency key unique). Items of a
  record cancelled before they reached the books stay, as `cancelled`.

Sync work is scheduled as `accounting.reconcile` timers (no new column or CHECK: timer kinds are
free text); the downgrade removes them with the tables.

All three are tenant data under forced RLS. The value sets are frozen copies (ADR 0006).
"""

from __future__ import annotations

from collections.abc import Sequence
from typing import Any

import sqlalchemy as sa
from alembic import op

from app.db.rls import tenant_rls_sql

revision: str = "0496"
down_revision: str | None = "0468"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None

TABLES = ("accounting_connections", "accounting_mappings", "accounting_sync_items")
PROVIDERS = ("zoho_books", "xero", "quickbooks")
CONNECTION_STATUSES = ("connected", "needs_reconnect", "disconnected")
MAPPING_KINDS = ("account", "tax", "item", "bank_account")
RECORD_TYPES = ("contact", "invoice", "credit_note", "debit_note", "payment")
ACTIONS = ("create", "update", "void")
SYNC_STATUSES = ("pending", "waiting", "sending", "done", "failed", "cancelled")
RECONCILE_TIMER = "accounting.reconcile"


def _in(column: str, values: Sequence[str]) -> str:
    listed = ", ".join(f"'{v}'" for v in values)
    return f"{column} IN ({listed})"


def _base_columns() -> list[sa.Column[Any]]:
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
        sa.Column("created_by", sa.Uuid(), nullable=True),
        sa.Column("updated_by", sa.Uuid(), nullable=True),
    ]


def upgrade() -> None:
    # ---------------------------------------------------------------- connections
    t = "accounting_connections"
    op.create_table(
        t,
        sa.Column("provider", sa.String(length=16), nullable=False),
        sa.Column("status", sa.String(length=16), nullable=False),
        sa.Column("external_org_id", sa.String(length=100), nullable=True),
        sa.Column("external_org_name", sa.String(length=200), nullable=True),
        sa.Column("credentials_ref", sa.Text(), nullable=True),
        sa.Column("connected_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("disconnected_at", sa.DateTime(timezone=True), nullable=True),
        *_base_columns(),
        sa.Column("version", sa.Integer(), nullable=False),
        sa.CheckConstraint(_in("provider", PROVIDERS), name=op.f(f"ck_{t}_provider_valid")),
        sa.CheckConstraint(_in("status", CONNECTION_STATUSES), name=op.f(f"ck_{t}_status_valid")),
        sa.CheckConstraint(
            "(status = 'disconnected') = (disconnected_at IS NOT NULL)",
            name=op.f(f"ck_{t}_disconnected_when_disconnected"),
        ),
        sa.PrimaryKeyConstraint("id", name=op.f(f"pk_{t}")),
    )
    op.create_index(op.f(f"ix_{t}_tenant_id"), t, ["tenant_id"])
    op.create_index("uq_accounting_connections_provider", t, ["tenant_id", "provider"], unique=True)
    op.create_index(
        "uq_accounting_connections_active",
        t,
        ["tenant_id"],
        unique=True,
        postgresql_where=sa.text("status <> 'disconnected'"),
    )

    # ---------------------------------------------------------------- mappings
    t = "accounting_mappings"
    op.create_table(
        t,
        sa.Column("provider", sa.String(length=16), nullable=False),
        sa.Column("kind", sa.String(length=16), nullable=False),
        sa.Column("local_key", sa.String(length=64), nullable=False),
        sa.Column("external_id", sa.String(length=100), nullable=False),
        sa.Column("external_name", sa.String(length=200), nullable=True),
        *_base_columns(),
        sa.CheckConstraint(_in("provider", PROVIDERS), name=op.f(f"ck_{t}_provider_valid")),
        sa.CheckConstraint(_in("kind", MAPPING_KINDS), name=op.f(f"ck_{t}_kind_valid")),
        sa.PrimaryKeyConstraint("id", name=op.f(f"pk_{t}")),
    )
    op.create_index(op.f(f"ix_{t}_tenant_id"), t, ["tenant_id"])
    op.create_index(
        "uq_accounting_mappings_key",
        t,
        ["tenant_id", "provider", "kind", "local_key"],
        unique=True,
    )

    # ---------------------------------------------------------------- sync items
    t = "accounting_sync_items"
    op.create_table(
        t,
        sa.Column("provider", sa.String(length=16), nullable=False),
        sa.Column("record_type", sa.String(length=16), nullable=False),
        sa.Column("record_id", sa.Uuid(), nullable=False),
        sa.Column("action", sa.String(length=8), nullable=False),
        sa.Column("record_version", sa.Integer(), nullable=False),
        sa.Column("idempotency_key", sa.String(length=200), nullable=False),
        sa.Column("status", sa.String(length=16), nullable=False),
        sa.Column("attempts", sa.Integer(), nullable=False),
        sa.Column("external_id", sa.String(length=100), nullable=True),
        sa.Column("error_code", sa.String(length=48), nullable=True),
        sa.Column("error_message", sa.String(length=500), nullable=True),
        sa.Column("next_attempt_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("done_at", sa.DateTime(timezone=True), nullable=True),
        *_base_columns(),
        sa.CheckConstraint(_in("provider", PROVIDERS), name=op.f(f"ck_{t}_provider_valid")),
        sa.CheckConstraint(
            _in("record_type", RECORD_TYPES), name=op.f(f"ck_{t}_record_type_valid")
        ),
        sa.CheckConstraint(_in("action", ACTIONS), name=op.f(f"ck_{t}_action_valid")),
        sa.CheckConstraint(_in("status", SYNC_STATUSES), name=op.f(f"ck_{t}_status_valid")),
        sa.CheckConstraint(
            "attempts >= 0 AND record_version >= 1", name=op.f(f"ck_{t}_counters_in_range")
        ),
        sa.CheckConstraint(
            "(status = 'done') = (done_at IS NOT NULL)", name=op.f(f"ck_{t}_done_at_when_done")
        ),
        sa.PrimaryKeyConstraint("id", name=op.f(f"pk_{t}")),
    )
    op.create_index(op.f(f"ix_{t}_tenant_id"), t, ["tenant_id"])
    op.create_index("uq_accounting_sync_items_key", t, ["idempotency_key"], unique=True)
    op.create_index("ix_accounting_sync_items_due", t, ["tenant_id", "status", "next_attempt_at"])
    op.create_index("ix_accounting_sync_items_record", t, ["tenant_id", "record_type", "record_id"])

    for table in TABLES:
        for statement in tenant_rls_sql(table):
            op.execute(statement)


def _unforced(table: str, *statements: str) -> None:
    op.execute(f"ALTER TABLE {table} NO FORCE ROW LEVEL SECURITY")
    for statement in statements:
        op.execute(statement)
    op.execute(f"ALTER TABLE {table} FORCE ROW LEVEL SECURITY")


def downgrade() -> None:
    _unforced("timers", f"DELETE FROM timers WHERE kind = '{RECONCILE_TIMER}'")
    for table in reversed(TABLES):
        op.drop_table(table)
