"""cloud drives: connected drives, shipment folders, uploaded document versions

Revision ID: 0535
Revises: 0560
Create Date: 2026-12-06

Written by hand (#332, ADR 0418).

New tenant tables (forced RLS):
- `drive_connections`: one connected Google Drive / OneDrive / Dropbox per workspace and provider
  (partial unique index on live rows), holding Composio's connected-account id only.
- `shipment_drive_syncs`: a shipment saved to a drive, its folder there (created on the first
  upload, so NULL until then) and whether new final versions follow (`enabled`).
- `drive_uploads`: each document version uploaded, unique per (sync, document version).

Approvals and autonomy policies learn the action `save_to_drive` and the recipient class
`own_storage`: their CHECKs are extended from the values the database allows now (the
live-values pattern of migrations 0075 and 0498), so other modules' values stay.

The downgrade removes the approvals and policies only this migration allows, then exactly the
values it added, then the tables. FORCE ROW LEVEL SECURITY hides rows even from the owner, so the
statements that must see every workspace lift it inside this migration's transaction.
"""

from __future__ import annotations

import re
from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

from app.db.rls import tenant_rls_sql

revision: str = "0535"
down_revision: str | None = "0560"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None

ACTION = "save_to_drive"
RECIPIENT_CLASS = "own_storage"
# (table, column) -> (values added, nullable column)
ADDED: dict[tuple[str, str], tuple[tuple[str, ...], bool]] = {
    ("approvals", "action_type"): ((ACTION,), False),
    ("autonomy_policies", "action_type"): ((ACTION,), False),
    ("approvals", "recipient_class"): ((RECIPIENT_CLASS,), True),
    ("autonomy_policies", "recipient_class"): ((RECIPIENT_CLASS,), False),
}
TABLES = ("drive_uploads", "shipment_drive_syncs", "drive_connections")


def _in(values: Sequence[str]) -> str:
    return ", ".join(f"'{v}'" for v in values)


def _name(table: str, column: str) -> str:
    return f"ck_{table}_{column}_valid"


def _live_values(table: str, column: str) -> tuple[str, ...]:
    """The values the column's CHECK allows today (whatever migrations ran before)."""
    definition = str(
        op.get_bind()
        .execute(
            sa.text(
                "SELECT pg_get_constraintdef(oid) FROM pg_constraint "
                "WHERE conname = :name AND conrelid = CAST(:table AS regclass)"
            ),
            {"name": _name(table, column), "table": table},
        )
        .scalar_one()
    )
    return tuple(dict.fromkeys(re.findall(r"'([^']+)'", definition)))


def _set(table: str, column: str, values: Sequence[str], *, nullable: bool) -> None:
    check = f"{column} IN ({_in(values)})"
    if nullable:
        check = f"{column} IS NULL OR {check}"
    op.execute(f"ALTER TABLE {table} DROP CONSTRAINT IF EXISTS {_name(table, column)}")
    op.execute(f"ALTER TABLE {table} ADD CONSTRAINT {_name(table, column)} CHECK ({check})")


def _unforced(table: str, statement: str) -> None:
    op.execute(f"ALTER TABLE {table} NO FORCE ROW LEVEL SECURITY")
    op.execute(statement)
    op.execute(f"ALTER TABLE {table} FORCE ROW LEVEL SECURITY")


def _timestamps() -> list[sa.Column[object]]:
    return [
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
    ]


def upgrade() -> None:
    for (table, column), (values, nullable) in ADDED.items():
        current = _live_values(table, column)
        _set(table, column, (*current, *(v for v in values if v not in current)), nullable=nullable)

    t = "drive_connections"
    op.create_table(
        t,
        sa.Column("provider", sa.String(length=16), nullable=False),
        sa.Column("composio_connection_id", sa.String(length=255), nullable=False),
        sa.Column("root_folder_id", sa.String(length=255), nullable=True),
        sa.Column("root_folder_name", sa.Text(), nullable=True),
        sa.Column("status", sa.String(length=16), nullable=False),
        sa.Column("id", sa.Uuid(), nullable=False),
        sa.Column("tenant_id", sa.Uuid(), nullable=False),
        *_timestamps(),
        sa.Column("version", sa.Integer(), nullable=False),
        sa.Column("archived_at", sa.DateTime(timezone=True), nullable=True),
        sa.CheckConstraint(
            "provider IN ('google_drive', 'onedrive', 'dropbox')",
            name=op.f(f"ck_{t}_provider_valid"),
        ),
        sa.CheckConstraint(
            "status IN ('pending', 'active', 'error', 'disconnected')",
            name=op.f(f"ck_{t}_status_valid"),
        ),
        sa.PrimaryKeyConstraint("id", name=op.f(f"pk_{t}")),
        sa.UniqueConstraint("composio_connection_id", name=op.f(f"uq_{t}_composio_connection_id")),
    )
    op.create_index(op.f(f"ix_{t}_tenant_id"), t, ["tenant_id"])
    op.create_index(
        "uq_drive_connections_live_provider",
        t,
        ["tenant_id", "provider"],
        unique=True,
        postgresql_where=sa.text("archived_at IS NULL"),
    )

    t = "shipment_drive_syncs"
    op.create_table(
        t,
        sa.Column("shipment_id", sa.Uuid(), nullable=False),
        sa.Column("connection_id", sa.Uuid(), nullable=False),
        sa.Column("folder_id", sa.String(length=255), nullable=True),
        sa.Column("enabled", sa.Boolean(), nullable=False),
        sa.Column("last_synced_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("id", sa.Uuid(), nullable=False),
        sa.Column("tenant_id", sa.Uuid(), nullable=False),
        *_timestamps(),
        sa.ForeignKeyConstraint(
            ["shipment_id"],
            ["shipments.id"],
            name=op.f(f"fk_{t}_shipment_id_shipments"),
            ondelete="RESTRICT",
        ),
        sa.ForeignKeyConstraint(
            ["connection_id"],
            ["drive_connections.id"],
            name=op.f(f"fk_{t}_connection_id_drive_connections"),
            ondelete="RESTRICT",
        ),
        sa.PrimaryKeyConstraint("id", name=op.f(f"pk_{t}")),
        sa.UniqueConstraint("shipment_id", "connection_id", name=op.f(f"uq_{t}_shipment_id")),
    )
    op.create_index(op.f(f"ix_{t}_tenant_id"), t, ["tenant_id"])
    op.create_index(op.f(f"ix_{t}_shipment_id"), t, ["shipment_id"])
    op.create_index(op.f(f"ix_{t}_connection_id"), t, ["connection_id"])

    t = "drive_uploads"
    op.create_table(
        t,
        sa.Column("sync_id", sa.Uuid(), nullable=False),
        sa.Column("document_id", sa.Uuid(), nullable=False),
        sa.Column("document_version", sa.Integer(), nullable=False),
        sa.Column("drive_file_id", sa.String(length=255), nullable=True),
        sa.Column("status", sa.String(length=16), nullable=False),
        sa.Column("error", sa.Text(), nullable=True),
        sa.Column(
            "created_at",
            sa.DateTime(timezone=True),
            server_default=sa.text("now()"),
            nullable=False,
        ),
        sa.Column("id", sa.Uuid(), nullable=False),
        sa.Column("tenant_id", sa.Uuid(), nullable=False),
        sa.CheckConstraint(
            "status IN ('uploading', 'uploaded', 'failed')", name=op.f(f"ck_{t}_status_valid")
        ),
        sa.ForeignKeyConstraint(
            ["sync_id"],
            ["shipment_drive_syncs.id"],
            name=op.f(f"fk_{t}_sync_id_shipment_drive_syncs"),
            ondelete="RESTRICT",
        ),
        sa.ForeignKeyConstraint(
            ["document_id"],
            ["documents.id"],
            name=op.f(f"fk_{t}_document_id_documents"),
            ondelete="RESTRICT",
        ),
        sa.PrimaryKeyConstraint("id", name=op.f(f"pk_{t}")),
        sa.UniqueConstraint("sync_id", "document_id", name=op.f(f"uq_{t}_sync_id")),
    )
    op.create_index(op.f(f"ix_{t}_tenant_id"), t, ["tenant_id"])
    op.create_index(op.f(f"ix_{t}_sync_id"), t, ["sync_id"])
    op.create_index(op.f(f"ix_{t}_document_id"), t, ["document_id"])

    for table in reversed(TABLES):
        for stmt in tenant_rls_sql(table):
            op.execute(stmt)


def downgrade() -> None:
    for table in TABLES:
        # Dropping a table drops its indexes, constraints and policy with it.
        op.drop_table(table)
    # Rows only the values added here allow go first, then exactly those values leave the CHECKs.
    _unforced(
        "approvals",
        f"DELETE FROM approvals WHERE action_type = '{ACTION}' "
        f"OR recipient_class = '{RECIPIENT_CLASS}'",
    )
    _unforced(
        "autonomy_policies",
        f"DELETE FROM autonomy_policies WHERE action_type = '{ACTION}' "
        f"OR recipient_class = '{RECIPIENT_CLASS}'",
    )
    for (table, column), (values, nullable) in ADDED.items():
        kept = tuple(v for v in _live_values(table, column) if v not in values)
        _set(table, column, kept, nullable=nullable)
