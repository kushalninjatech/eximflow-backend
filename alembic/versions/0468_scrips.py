"""duty-credit scrips: scrips, their incentive links and movements

Revision ID: 0468
Revises: 0466
Create Date: 2026-12-03

Written by hand (ADR 0377).

- New tenant tables (forced RLS): `scrips` (a duty-credit scrip under a pack programme, recorded
  only), `scrip_incentive_links` (the credited claims it came from) and `scrip_movements` (credit
  used against an import or transferred to another trader; reversed, never deleted).
- Record subjects gain `scrip` on comments, file links, interactions, outbound messages, message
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

from app.db.rls import tenant_rls_sql

revision: str = "0468"
down_revision: str | None = "0466"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None

NEW_TABLES = ("scrips", "scrip_incentive_links", "scrip_movements")
NEW_SUBJECT = "scrip"
SUBJECT_TABLES = ("comments", "file_links", "interactions", "outbound_messages", "desk_cases")
# Tables whose subject is optional (message templates).
NULLABLE_SUBJECT_TABLES = ("message_templates",)
EXPIRY_TIMER = "scrip.expiry"
MONEY = sa.Numeric(precision=18, scale=4)
STATUSES = ("active", "partly_used", "used", "transferred", "expired")
KINDS = ("utilise", "transfer")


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
    # ---------------------------------------------------------------- scrips
    statuses = ", ".join(f"'{s}'" for s in STATUSES)
    op.create_table(
        "scrips",
        sa.Column("number", sa.String(length=64), nullable=False),
        sa.Column("pack_code", sa.String(length=8), nullable=False),
        sa.Column("programme_code", sa.String(length=48), nullable=False),
        sa.Column("currency", sa.String(length=3), nullable=False),
        sa.Column("face_value", MONEY, nullable=False),
        sa.Column("issued_on", sa.Date(), nullable=False),
        sa.Column("expires_on", sa.Date(), nullable=False),
        sa.Column("utilised_amount", MONEY, server_default=sa.text("0"), nullable=False),
        sa.Column("transferred_amount", MONEY, server_default=sa.text("0"), nullable=False),
        sa.Column("balance_amount", MONEY, nullable=False),
        sa.Column("status", sa.String(length=16), nullable=False),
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
        sa.CheckConstraint(f"status IN ({statuses})", name=op.f("ck_scrips_status_valid")),
        sa.CheckConstraint("currency ~ '^[A-Z]{3}$'", name=op.f("ck_scrips_currency_format")),
        sa.CheckConstraint(
            "programme_code ~ '^[A-Z][A-Z0-9_]{1,47}$'", name=op.f("ck_scrips_programme_format")
        ),
        sa.CheckConstraint("face_value > 0", name=op.f("ck_scrips_face_value_positive")),
        sa.CheckConstraint("utilised_amount >= 0", name=op.f("ck_scrips_utilised_not_negative")),
        sa.CheckConstraint(
            "transferred_amount >= 0", name=op.f("ck_scrips_transferred_not_negative")
        ),
        sa.CheckConstraint("balance_amount >= 0", name=op.f("ck_scrips_balance_not_negative")),
        sa.CheckConstraint(
            "balance_amount = face_value - utilised_amount - transferred_amount",
            name=op.f("ck_scrips_balance_adds_up"),
        ),
        sa.CheckConstraint("expires_on > issued_on", name=op.f("ck_scrips_expires_after_issue")),
        sa.PrimaryKeyConstraint("id", name=op.f("pk_scrips")),
    )
    op.create_index(op.f("ix_scrips_tenant_id"), "scrips", ["tenant_id"])
    op.create_index(
        "uq_scrips_tenant_programme_number",
        "scrips",
        ["tenant_id", "programme_code", "number"],
        unique=True,
        postgresql_where=sa.text("archived_at IS NULL"),
    )
    op.create_index("ix_scrips_status", "scrips", ["tenant_id", "status", "expires_on"])
    op.create_index("ix_scrips_expiry", "scrips", ["tenant_id", "expires_on", "created_at"])

    # ---------------------------------------------------------------- links to claims
    op.create_table(
        "scrip_incentive_links",
        sa.Column("scrip_id", sa.Uuid(), nullable=False),
        sa.Column("incentive_id", sa.Uuid(), nullable=False),
        sa.Column("tenant_id", sa.Uuid(), nullable=False),
        sa.ForeignKeyConstraint(
            ["scrip_id"],
            ["scrips.id"],
            name=op.f("fk_scrip_incentive_links_scrip_id_scrips"),
            ondelete="CASCADE",
        ),
        sa.ForeignKeyConstraint(
            ["incentive_id"],
            ["incentive_claims.id"],
            name=op.f("fk_scrip_incentive_links_incentive_id_incentive_claims"),
            ondelete="RESTRICT",
        ),
        sa.PrimaryKeyConstraint("scrip_id", "incentive_id", name=op.f("pk_scrip_incentive_links")),
    )
    op.create_index(
        op.f("ix_scrip_incentive_links_tenant_id"), "scrip_incentive_links", ["tenant_id"]
    )
    op.create_index(
        "ix_scrip_incentive_links_incentive",
        "scrip_incentive_links",
        ["tenant_id", "incentive_id"],
    )

    # ---------------------------------------------------------------- movements
    kinds = ", ".join(f"'{k}'" for k in KINDS)
    op.create_table(
        "scrip_movements",
        sa.Column("scrip_id", sa.Uuid(), nullable=False),
        sa.Column("kind", sa.String(length=16), nullable=False),
        sa.Column("amount", MONEY, nullable=False),
        sa.Column("on", sa.Date(), nullable=False),
        sa.Column("reference", sa.String(length=64), nullable=True),
        sa.Column("customs_declaration_id", sa.Uuid(), nullable=True),
        sa.Column("counterparty", sa.String(length=200), nullable=True),
        sa.Column("price", MONEY, nullable=True),
        sa.Column(
            "created_at",
            sa.DateTime(timezone=True),
            server_default=sa.text("now()"),
            nullable=False,
        ),
        sa.Column("created_by", sa.Uuid(), nullable=True),
        sa.Column("reversed_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("reversal_reason", sa.String(length=500), nullable=True),
        sa.Column("id", sa.Uuid(), nullable=False),
        sa.Column("tenant_id", sa.Uuid(), nullable=False),
        sa.CheckConstraint(f"kind IN ({kinds})", name=op.f("ck_scrip_movements_kind_valid")),
        sa.CheckConstraint("amount > 0", name=op.f("ck_scrip_movements_amount_positive")),
        sa.CheckConstraint(
            "price IS NULL OR price >= 0", name=op.f("ck_scrip_movements_price_not_negative")
        ),
        sa.CheckConstraint(
            "kind <> 'utilise' OR (reference IS NOT NULL AND counterparty IS NULL"
            " AND price IS NULL)",
            name=op.f("ck_scrip_movements_utilise_complete"),
        ),
        sa.CheckConstraint(
            "kind <> 'transfer' OR (counterparty IS NOT NULL AND price IS NOT NULL"
            " AND customs_declaration_id IS NULL)",
            name=op.f("ck_scrip_movements_transfer_complete"),
        ),
        sa.CheckConstraint(
            "(reversed_at IS NULL) = (reversal_reason IS NULL)",
            name=op.f("ck_scrip_movements_reversal_has_reason"),
        ),
        sa.ForeignKeyConstraint(
            ["scrip_id"],
            ["scrips.id"],
            name=op.f("fk_scrip_movements_scrip_id_scrips"),
            ondelete="RESTRICT",
        ),
        sa.ForeignKeyConstraint(
            ["customs_declaration_id"],
            ["customs_declarations.id"],
            name=op.f("fk_scrip_movements_customs_declaration_id_customs_declarations"),
            ondelete="RESTRICT",
        ),
        sa.PrimaryKeyConstraint("id", name=op.f("pk_scrip_movements")),
    )
    op.create_index(op.f("ix_scrip_movements_tenant_id"), "scrip_movements", ["tenant_id"])
    op.create_index(
        op.f("ix_scrip_movements_customs_declaration_id"),
        "scrip_movements",
        ["customs_declaration_id"],
    )
    op.create_index(
        "ix_scrip_movements_scrip", "scrip_movements", ["tenant_id", "scrip_id", "created_at"]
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
    # What was recorded about scrips goes with them.
    for table in (*SUBJECT_TABLES, *NULLABLE_SUBJECT_TABLES):
        _unforced(table, f"DELETE FROM {table} WHERE subject_type = '{NEW_SUBJECT}'")
        _set_subjects(table, [s for s in _subjects(table) if s != NEW_SUBJECT])
    _unforced("tasks", f"DELETE FROM tasks WHERE record_type = '{NEW_SUBJECT}'")
    _unforced("timers", f"DELETE FROM timers WHERE kind = '{EXPIRY_TIMER}'")
    _unforced("notifications", f"DELETE FROM notifications WHERE subject_type = '{NEW_SUBJECT}'")

    op.drop_index("ix_scrip_movements_scrip", table_name="scrip_movements")
    op.drop_index(op.f("ix_scrip_movements_customs_declaration_id"), table_name="scrip_movements")
    op.drop_index(op.f("ix_scrip_movements_tenant_id"), table_name="scrip_movements")
    op.drop_table("scrip_movements")

    op.drop_index("ix_scrip_incentive_links_incentive", table_name="scrip_incentive_links")
    op.drop_index(op.f("ix_scrip_incentive_links_tenant_id"), table_name="scrip_incentive_links")
    op.drop_table("scrip_incentive_links")

    op.drop_index("ix_scrips_expiry", table_name="scrips")
    op.drop_index("ix_scrips_status", table_name="scrips")
    op.drop_index("uq_scrips_tenant_programme_number", table_name="scrips")
    op.drop_index(op.f("ix_scrips_tenant_id"), table_name="scrips")
    op.drop_table("scrips")
