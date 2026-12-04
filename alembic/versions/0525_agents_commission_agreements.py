"""sales representatives and commission agreements

Revision ID: 0525
Revises: 0496
Create Date: 2026-12-04

Written by hand (ADR 0411).

- Parties gain the role `agent` (a sales representative paid a commission). The roles CHECK (and
  the document types' issuer-role CHECK, which lists the same values) are read from the catalog
  and extended, so this composes with other migrations that add roles in either order; the
  downgrade removes only this value.
- New tenant table (forced RLS): `commission_agreements` (who a representative covers, the basis,
  rate or fixed amount, when it is earned and for which dates).
- `sales_orders` gains `agent_id` and `commission_agreement_id` (both nullable).
- Record subjects gain `commission_agreement` on comments, file links, interactions, outbound
  messages, message templates and desk cases (read from the catalog and extended).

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

revision: str = "0525"
down_revision: str | None = "0496"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None

NEW_TABLE = "commission_agreements"
NEW_ROLE = "agent"
NEW_SUBJECT = "commission_agreement"
SUBJECT_TABLES = ("comments", "file_links", "interactions", "outbound_messages", "desk_cases")
# Tables whose subject is optional (message templates).
NULLABLE_SUBJECT_TABLES = ("message_templates",)
BASES = ("fob_value", "invoice_value", "fixed_per_unit", "fixed_per_order")
EARNED_ON = ("invoice_finalised", "payment_received")
STATUSES = ("active", "suspended", "ended")
BASIS_FIELDS_CHECK = (
    "(basis IN ('fob_value', 'invoice_value') AND rate_pct IS NOT NULL AND amount IS NULL"
    " AND currency IS NULL)"
    " OR (basis IN ('fixed_per_unit', 'fixed_per_order') AND rate_pct IS NULL"
    " AND amount IS NOT NULL AND currency IS NOT NULL)"
)


def _listed(values: Sequence[str]) -> str:
    return ", ".join(f"'{v}'" for v in values)


def _unforced(table: str, *statements: str) -> None:
    op.execute(f"ALTER TABLE {table} NO FORCE ROW LEVEL SECURITY")
    for statement in statements:
        op.execute(statement)
    op.execute(f"ALTER TABLE {table} FORCE ROW LEVEL SECURITY")


def _check_values(table: str, name: str) -> list[str]:
    """The values a CHECK allows today, read from the catalog."""
    definition = (
        op.get_bind()
        .execute(
            sa.text(
                "SELECT pg_get_constraintdef(c.oid) FROM pg_constraint c"
                " WHERE c.conrelid = CAST(:table AS regclass) AND c.conname = :name"
            ),
            {"table": table, "name": name},
        )
        .scalar_one()
    )
    return list(dict.fromkeys(re.findall(r"'([a-z_]+)'", str(definition))))


def _replace_check(table: str, name: str, expr: str) -> None:
    op.execute(f"ALTER TABLE {table} DROP CONSTRAINT {name}")
    op.execute(f"ALTER TABLE {table} ADD CONSTRAINT {name} CHECK ({expr})")


# ---------------------------------------------------------------- party roles

ROLES_CHECK = "ck_parties_roles_valid"
ISSUER_CHECK = "ck_document_types_default_issuer_role_valid"


def _set_roles(values: Sequence[str]) -> None:
    _replace_check("parties", ROLES_CHECK, f"roles <@ ARRAY[{_listed(values)}]::varchar[]")


def _set_issuer_roles(values: Sequence[str]) -> None:
    _replace_check(
        "document_types",
        ISSUER_CHECK,
        f"default_issuer_role IS NULL OR default_issuer_role IN ({_listed(values)})",
    )


# ---------------------------------------------------------------- record subjects


def _subjects(table: str) -> list[str]:
    return _check_values(table, f"ck_{table}_subject_type_valid")


def _set_subjects(table: str, values: Sequence[str]) -> None:
    expr = f"subject_type IN ({_listed(values)})"
    if table in NULLABLE_SUBJECT_TABLES:
        expr = f"subject_type IS NULL OR {expr}"
    _replace_check(table, f"ck_{table}_subject_type_valid", expr)


def upgrade() -> None:
    # ---------------------------------------------------------------- the role
    roles = _check_values("parties", ROLES_CHECK)
    if NEW_ROLE not in roles:
        _set_roles([*roles, NEW_ROLE])
    issuers = _check_values("document_types", ISSUER_CHECK)
    if NEW_ROLE not in issuers:
        _set_issuer_roles([*issuers, NEW_ROLE])

    # ---------------------------------------------------------------- agreements
    op.create_table(
        NEW_TABLE,
        sa.Column("agent_id", sa.Uuid(), nullable=False),
        sa.Column("name", sa.String(length=200), nullable=False),
        sa.Column(
            "scope_buyer_ids",
            postgresql.ARRAY(sa.Uuid()),
            server_default=sa.text("'{}'"),
            nullable=False,
        ),
        sa.Column(
            "scope_countries",
            postgresql.ARRAY(sa.CHAR(length=2)),
            server_default=sa.text("'{}'"),
            nullable=False,
        ),
        sa.Column("basis", sa.String(length=24), nullable=False),
        sa.Column("rate_pct", sa.Numeric(precision=9, scale=4), nullable=True),
        sa.Column("amount", sa.Numeric(precision=18, scale=4), nullable=True),
        sa.Column("currency", sa.CHAR(length=3), nullable=True),
        sa.Column(
            "earned_on",
            sa.String(length=24),
            server_default=sa.text("'payment_received'"),
            nullable=False,
        ),
        sa.Column("valid_from", sa.Date(), nullable=False),
        sa.Column("valid_to", sa.Date(), nullable=True),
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
        sa.CheckConstraint(
            f"basis IN ({_listed(BASES)})", name=op.f("ck_commission_agreements_basis_valid")
        ),
        sa.CheckConstraint(
            f"earned_on IN ({_listed(EARNED_ON)})",
            name=op.f("ck_commission_agreements_earned_on_valid"),
        ),
        sa.CheckConstraint(
            f"status IN ({_listed(STATUSES)})", name=op.f("ck_commission_agreements_status_valid")
        ),
        sa.CheckConstraint(BASIS_FIELDS_CHECK, name=op.f("ck_commission_agreements_basis_fields")),
        sa.CheckConstraint(
            "rate_pct IS NULL OR (rate_pct > 0 AND rate_pct <= 100)",
            name=op.f("ck_commission_agreements_rate_pct_range"),
        ),
        sa.CheckConstraint(
            "amount IS NULL OR amount > 0", name=op.f("ck_commission_agreements_amount_positive")
        ),
        sa.CheckConstraint(
            "currency IS NULL OR currency ~ '^[A-Z]{3}$'",
            name=op.f("ck_commission_agreements_currency_format"),
        ),
        sa.CheckConstraint(
            "valid_to IS NULL OR valid_to >= valid_from",
            name=op.f("ck_commission_agreements_valid_dates"),
        ),
        sa.ForeignKeyConstraint(
            ["agent_id"],
            ["parties.id"],
            name=op.f("fk_commission_agreements_agent_id_parties"),
            ondelete="RESTRICT",
        ),
        sa.PrimaryKeyConstraint("id", name=op.f("pk_commission_agreements")),
    )
    op.create_index(op.f("ix_commission_agreements_tenant_id"), NEW_TABLE, ["tenant_id"])
    op.create_index(op.f("ix_commission_agreements_agent_id"), NEW_TABLE, ["agent_id"])
    op.create_index(
        "ix_commission_agreements_agent", NEW_TABLE, ["tenant_id", "agent_id", "status"]
    )
    for stmt in tenant_rls_sql(NEW_TABLE):
        op.execute(stmt)

    # ---------------------------------------------------------------- sales orders
    op.add_column("sales_orders", sa.Column("agent_id", sa.Uuid(), nullable=True))
    op.add_column("sales_orders", sa.Column("commission_agreement_id", sa.Uuid(), nullable=True))
    op.create_foreign_key(
        op.f("fk_sales_orders_agent_id_parties"),
        "sales_orders",
        "parties",
        ["agent_id"],
        ["id"],
        ondelete="RESTRICT",
    )
    op.create_foreign_key(
        op.f("fk_sales_orders_commission_agreement_id_commission_agreements"),
        "sales_orders",
        NEW_TABLE,
        ["commission_agreement_id"],
        ["id"],
        ondelete="RESTRICT",
    )
    op.create_index(op.f("ix_sales_orders_agent_id"), "sales_orders", ["agent_id"])
    op.create_index(
        op.f("ix_sales_orders_commission_agreement_id"),
        "sales_orders",
        ["commission_agreement_id"],
    )

    # ---------------------------------------------------------------- record subjects
    for table in (*SUBJECT_TABLES, *NULLABLE_SUBJECT_TABLES):
        current = _subjects(table)
        if NEW_SUBJECT not in current:
            _set_subjects(table, [*current, NEW_SUBJECT])


def downgrade() -> None:
    # What was recorded about agreements goes with them.
    for table in (*SUBJECT_TABLES, *NULLABLE_SUBJECT_TABLES):
        _unforced(table, f"DELETE FROM {table} WHERE subject_type = '{NEW_SUBJECT}'")
        _set_subjects(table, [s for s in _subjects(table) if s != NEW_SUBJECT])
    _unforced("tasks", f"DELETE FROM tasks WHERE record_type = '{NEW_SUBJECT}'")
    _unforced("notifications", f"DELETE FROM notifications WHERE subject_type = '{NEW_SUBJECT}'")

    op.drop_index(op.f("ix_sales_orders_commission_agreement_id"), table_name="sales_orders")
    op.drop_index(op.f("ix_sales_orders_agent_id"), table_name="sales_orders")
    op.drop_constraint(
        op.f("fk_sales_orders_commission_agreement_id_commission_agreements"),
        "sales_orders",
        type_="foreignkey",
    )
    op.drop_constraint(op.f("fk_sales_orders_agent_id_parties"), "sales_orders", type_="foreignkey")
    op.drop_column("sales_orders", "commission_agreement_id")
    op.drop_column("sales_orders", "agent_id")

    op.drop_index("ix_commission_agreements_agent", table_name=NEW_TABLE)
    op.drop_index(op.f("ix_commission_agreements_agent_id"), table_name=NEW_TABLE)
    op.drop_index(op.f("ix_commission_agreements_tenant_id"), table_name=NEW_TABLE)
    op.drop_table(NEW_TABLE)

    # A party that was only a representative becomes `other` (a party keeps at least one role).
    _unforced(
        "parties",
        "UPDATE parties SET roles = CASE WHEN roles = ARRAY['agent']::varchar[]"
        " THEN ARRAY['other']::varchar[] ELSE array_remove(roles, 'agent') END"
        " WHERE 'agent' = ANY(roles)",
    )
    _set_roles([r for r in _check_values("parties", ROLES_CHECK) if r != NEW_ROLE])
    op.execute(
        "UPDATE document_types SET default_issuer_role = NULL WHERE default_issuer_role = 'agent'"
    )
    _set_issuer_roles([r for r in _check_values("document_types", ISSUER_CHECK) if r != NEW_ROLE])
