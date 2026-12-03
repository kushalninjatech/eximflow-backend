"""duty-relief authorisation ledgers: authorisations, their items and links

Revision ID: 0466
Revises: 0460
Create Date: 2026-12-03

Written by hand (ADR 0376).

- New tenant tables (forced RLS): `relief_authorisations` (an authorisation under a pack's relief
  programme: number, dates, currency, duty saved, export obligation, status, closing reference),
  `relief_authorisation_items` (import entitlements) and `relief_authorisation_links` (imports
  debiting an item, exports discharging the obligation; manual, from a relief claim, or from a
  customs declaration).
- The authorisation number is unique per tenant, pack and programme among live rows; a relief
  claim links to one authorisation at most once.

The downgrade drops the three tables (what was recorded about authorisations goes with them).
"""

from __future__ import annotations

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

from app.db.rls import tenant_rls_sql

revision: str = "0466"
down_revision: str | None = "0460"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None

NEW_TABLES = ("relief_authorisations", "relief_authorisation_items", "relief_authorisation_links")
MONEY = sa.Numeric(precision=18, scale=4)
STATUSES = ("active", "obligation_fulfilled", "closure_applied", "closed", "expired")
KINDS = ("import", "export")
SOURCES = ("manual", "claim", "declaration")


def _in(column: str, values: Sequence[str]) -> str:
    return f"{column} IN ({', '.join(repr(v) for v in values)})"


def upgrade() -> None:
    # ---------------------------------------------------------------- authorisations
    t = "relief_authorisations"
    op.create_table(
        t,
        sa.Column("number", sa.String(length=64), nullable=False),
        sa.Column("pack_code", sa.String(length=8), nullable=False),
        sa.Column("programme_code", sa.String(length=48), nullable=False),
        sa.Column("issued_on", sa.Date(), nullable=False),
        sa.Column("import_valid_until", sa.Date(), nullable=False),
        sa.Column("obligation_due_on", sa.Date(), nullable=False),
        sa.Column("currency", sa.String(length=3), nullable=False),
        sa.Column("duty_saved", MONEY, nullable=False),
        sa.Column("eo_required_value", MONEY, nullable=False),
        sa.Column("status", sa.String(length=24), nullable=False),
        sa.Column("closing_ref", sa.String(length=64), nullable=True),
        sa.Column("closed_on", sa.Date(), nullable=True),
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
        sa.CheckConstraint(_in("status", STATUSES), name=op.f(f"ck_{t}_status_valid")),
        sa.CheckConstraint("currency ~ '^[A-Z]{3}$'", name=op.f(f"ck_{t}_currency_format")),
        sa.CheckConstraint(
            "programme_code ~ '^[A-Z][A-Z0-9_]{1,47}$'", name=op.f(f"ck_{t}_programme_format")
        ),
        sa.CheckConstraint("duty_saved >= 0", name=op.f(f"ck_{t}_duty_saved_non_negative")),
        sa.CheckConstraint("eo_required_value >= 0", name=op.f(f"ck_{t}_eo_required_non_negative")),
        sa.CheckConstraint(
            "import_valid_until >= issued_on", name=op.f(f"ck_{t}_import_valid_after_issue")
        ),
        sa.CheckConstraint(
            "obligation_due_on >= issued_on", name=op.f(f"ck_{t}_obligation_after_issue")
        ),
        sa.PrimaryKeyConstraint("id", name=op.f(f"pk_{t}")),
    )
    op.create_index(op.f(f"ix_{t}_tenant_id"), t, ["tenant_id"])
    op.create_index(
        "uq_relief_authorisations_number",
        t,
        ["tenant_id", "pack_code", "programme_code", "number"],
        unique=True,
        postgresql_where=sa.text("archived_at IS NULL"),
    )
    op.create_index(
        "ix_relief_authorisations_status", t, ["tenant_id", "status", "obligation_due_on"]
    )

    # ---------------------------------------------------------------- items
    t = "relief_authorisation_items"
    op.create_table(
        t,
        sa.Column("authorisation_id", sa.Uuid(), nullable=False),
        sa.Column("line_no", sa.Integer(), nullable=False),
        sa.Column("description", sa.String(length=500), nullable=False),
        sa.Column("hs_code", sa.String(length=16), nullable=True),
        sa.Column("unit", sa.String(length=3), nullable=False),
        sa.Column("allowed_quantity", MONEY, nullable=True),
        sa.Column("allowed_value", MONEY, nullable=False),
        sa.Column("id", sa.Uuid(), nullable=False),
        sa.Column("tenant_id", sa.Uuid(), nullable=False),
        sa.CheckConstraint("line_no >= 1", name=op.f(f"ck_{t}_line_no_positive")),
        sa.CheckConstraint(
            "allowed_quantity IS NULL OR allowed_quantity > 0",
            name=op.f(f"ck_{t}_allowed_quantity_positive"),
        ),
        sa.CheckConstraint("allowed_value >= 0", name=op.f(f"ck_{t}_allowed_value_non_negative")),
        sa.ForeignKeyConstraint(
            ["authorisation_id"],
            ["relief_authorisations.id"],
            name=op.f(f"fk_{t}_authorisation_id_relief_authorisations"),
            ondelete="RESTRICT",
        ),
        sa.PrimaryKeyConstraint("id", name=op.f(f"pk_{t}")),
    )
    op.create_index(op.f(f"ix_{t}_tenant_id"), t, ["tenant_id"])
    op.create_index(
        "uq_relief_authorisation_items_line",
        t,
        ["tenant_id", "authorisation_id", "line_no"],
        unique=True,
    )

    # ---------------------------------------------------------------- links
    t = "relief_authorisation_links"
    op.create_table(
        t,
        sa.Column("authorisation_id", sa.Uuid(), nullable=False),
        sa.Column("kind", sa.String(length=8), nullable=False),
        sa.Column("source", sa.String(length=16), nullable=False),
        sa.Column("claim_id", sa.Uuid(), nullable=True),
        sa.Column("customs_declaration_id", sa.Uuid(), nullable=True),
        sa.Column("document_ref", sa.String(length=64), nullable=False),
        sa.Column("document_date", sa.Date(), nullable=False),
        sa.Column("line_no", sa.Integer(), nullable=False),
        sa.Column("item_id", sa.Uuid(), nullable=True),
        sa.Column("quantity", MONEY, nullable=True),
        sa.Column("unit", sa.String(length=3), nullable=True),
        sa.Column("value", MONEY, nullable=False),
        sa.Column(
            "created_at",
            sa.DateTime(timezone=True),
            server_default=sa.text("now()"),
            nullable=False,
        ),
        sa.Column("created_by", sa.Uuid(), nullable=True),
        sa.Column("id", sa.Uuid(), nullable=False),
        sa.Column("tenant_id", sa.Uuid(), nullable=False),
        sa.CheckConstraint(_in("kind", KINDS), name=op.f(f"ck_{t}_kind_valid")),
        sa.CheckConstraint(_in("source", SOURCES), name=op.f(f"ck_{t}_source_valid")),
        sa.CheckConstraint("line_no >= 0", name=op.f(f"ck_{t}_line_no_non_negative")),
        sa.CheckConstraint(
            "quantity IS NULL OR quantity > 0", name=op.f(f"ck_{t}_quantity_positive")
        ),
        sa.CheckConstraint(
            "(quantity IS NULL) = (unit IS NULL)", name=op.f(f"ck_{t}_quantity_has_unit")
        ),
        sa.CheckConstraint("value >= 0", name=op.f(f"ck_{t}_value_non_negative")),
        sa.CheckConstraint(
            "(source = 'claim') = (claim_id IS NOT NULL)", name=op.f(f"ck_{t}_claim_source")
        ),
        sa.ForeignKeyConstraint(
            ["authorisation_id"],
            ["relief_authorisations.id"],
            name=op.f(f"fk_{t}_authorisation_id_relief_authorisations"),
            ondelete="RESTRICT",
        ),
        sa.ForeignKeyConstraint(
            ["claim_id"],
            ["incentive_claims.id"],
            name=op.f(f"fk_{t}_claim_id_incentive_claims"),
            ondelete="RESTRICT",
        ),
        sa.ForeignKeyConstraint(
            ["customs_declaration_id"],
            ["customs_declarations.id"],
            name=op.f(f"fk_{t}_customs_declaration_id_customs_declarations"),
            ondelete="RESTRICT",
        ),
        sa.ForeignKeyConstraint(
            ["item_id"],
            ["relief_authorisation_items.id"],
            name=op.f(f"fk_{t}_item_id_relief_authorisation_items"),
            ondelete="RESTRICT",
        ),
        sa.PrimaryKeyConstraint("id", name=op.f(f"pk_{t}")),
    )
    op.create_index(op.f(f"ix_{t}_tenant_id"), t, ["tenant_id"])
    op.create_index(op.f(f"ix_{t}_claim_id"), t, ["claim_id"])
    op.create_index(op.f(f"ix_{t}_customs_declaration_id"), t, ["customs_declaration_id"])
    op.create_index(op.f(f"ix_{t}_item_id"), t, ["item_id"])
    op.create_index(
        "uq_relief_authorisation_links_claim",
        t,
        ["authorisation_id", "claim_id"],
        unique=True,
        postgresql_where=sa.text("claim_id IS NOT NULL"),
    )
    op.create_index(
        "ix_relief_authorisation_links_authorisation",
        t,
        ["tenant_id", "authorisation_id", "document_date"],
    )

    for table in NEW_TABLES:
        for stmt in tenant_rls_sql(table):
            op.execute(stmt)


def downgrade() -> None:
    t = "relief_authorisation_links"
    op.drop_index("ix_relief_authorisation_links_authorisation", table_name=t)
    op.drop_index("uq_relief_authorisation_links_claim", table_name=t)
    op.drop_index(op.f(f"ix_{t}_item_id"), table_name=t)
    op.drop_index(op.f(f"ix_{t}_customs_declaration_id"), table_name=t)
    op.drop_index(op.f(f"ix_{t}_claim_id"), table_name=t)
    op.drop_index(op.f(f"ix_{t}_tenant_id"), table_name=t)
    op.drop_table(t)

    t = "relief_authorisation_items"
    op.drop_index("uq_relief_authorisation_items_line", table_name=t)
    op.drop_index(op.f(f"ix_{t}_tenant_id"), table_name=t)
    op.drop_table(t)

    t = "relief_authorisations"
    op.drop_index("ix_relief_authorisations_status", table_name=t)
    op.drop_index("uq_relief_authorisations_number", table_name=t)
    op.drop_index(op.f(f"ix_{t}_tenant_id"), table_name=t)
    op.drop_table(t)
