"""bank facilities: limits a bank sanctioned, their drawdowns and repayments

Revision ID: 0524
Revises: 0499
Create Date: 2026-12-04

ADR 0391. Two new tenant tables (forced RLS): `bank_facilities` (a trade-finance line with a bank
party; entity-scoped, versioned, archivable) and `facility_drawdowns` (money drawn against a line,
optionally linked to the shipment or bill it financed). Interest is informational only.

The downgrade removes the due timers and notifications the feature wrote before it drops the
tables. FORCE ROW LEVEL SECURITY hides rows even from the owner, so the clean-up lifts it for its
statements inside this migration's transaction and puts it back.
"""

from __future__ import annotations

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

from app.db.rls import tenant_rls_sql

revision: str = "0524"
down_revision: str | None = "0499"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None

NEW_TABLES = ("bank_facilities", "facility_drawdowns")
TIMER_KIND = "facility_drawdown_due"
FACILITY_SUBJECT = "bank_facility"
MONEY = sa.Numeric(precision=18, scale=4)
KINDS = (
    "pre_shipment",
    "pre_shipment_fc",
    "bill_discounting",
    "bill_negotiation",
    "overdraft",
    "import_loan",
    "trade_loan",
)
STATUSES = ("outstanding", "repaid", "overdue")


def _unforced(table: str, *statements: str) -> None:
    op.execute(f"ALTER TABLE {table} NO FORCE ROW LEVEL SECURITY")
    for statement in statements:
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
        sa.Column("created_by", sa.Uuid(), nullable=True),
        sa.Column("updated_by", sa.Uuid(), nullable=True),
    ]


def upgrade() -> None:
    t = "bank_facilities"
    kinds = ", ".join(f"'{k}'" for k in KINDS)
    op.create_table(
        t,
        sa.Column("bank_id", sa.Uuid(), nullable=False),
        sa.Column("kind", sa.String(length=24), nullable=False),
        sa.Column("name", sa.String(length=120), nullable=False),
        sa.Column("currency", sa.String(length=3), nullable=False),
        sa.Column("limit_amount", MONEY, nullable=False),
        sa.Column("tenor_days", sa.Integer(), nullable=True),
        sa.Column("interest_rate_pct", sa.Numeric(precision=9, scale=4), nullable=True),
        sa.Column("sanctioned_on", sa.Date(), nullable=True),
        sa.Column("review_on", sa.Date(), nullable=True),
        sa.Column("notes", sa.Text(), nullable=True),
        sa.Column("entity_id", sa.Uuid(), nullable=False),
        sa.Column("id", sa.Uuid(), nullable=False),
        sa.Column("tenant_id", sa.Uuid(), nullable=False),
        *_timestamps(),
        sa.Column("archived_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("version", sa.Integer(), nullable=False),
        sa.CheckConstraint(f"kind IN ({kinds})", name=op.f(f"ck_{t}_kind_valid")),
        sa.CheckConstraint("currency ~ '^[A-Z]{3}$'", name=op.f(f"ck_{t}_currency_format")),
        sa.CheckConstraint("length(trim(name)) > 0", name=op.f(f"ck_{t}_name_not_blank")),
        sa.CheckConstraint("limit_amount > 0", name=op.f(f"ck_{t}_limit_positive")),
        sa.CheckConstraint(
            "tenor_days IS NULL OR tenor_days > 0", name=op.f(f"ck_{t}_tenor_positive")
        ),
        sa.CheckConstraint(
            "interest_rate_pct IS NULL OR (interest_rate_pct >= 0 AND interest_rate_pct <= 100)",
            name=op.f(f"ck_{t}_rate_range"),
        ),
        sa.ForeignKeyConstraint(
            ["bank_id"],
            ["parties.id"],
            name=op.f(f"fk_{t}_bank_id_parties"),
            ondelete="RESTRICT",
        ),
        sa.ForeignKeyConstraint(
            ["entity_id"],
            ["legal_entities.id"],
            name=op.f(f"fk_{t}_entity_id_legal_entities"),
            ondelete="RESTRICT",
        ),
        sa.PrimaryKeyConstraint("id", name=op.f(f"pk_{t}")),
    )
    op.create_index(op.f(f"ix_{t}_tenant_id"), t, ["tenant_id"])
    op.create_index(op.f(f"ix_{t}_entity_id"), t, ["entity_id"])
    op.create_index("ix_bank_facilities_bank", t, ["tenant_id", "bank_id", "created_at"])
    op.create_index("ix_bank_facilities_kind", t, ["tenant_id", "kind", "created_at"])
    # The legal entity comes from the caller's chosen entity, else the workspace default
    # (ADR 0130 §2).
    op.execute(
        f"CREATE TRIGGER trg_{t}_entity BEFORE INSERT ON {t} "
        "FOR EACH ROW EXECUTE FUNCTION set_entity_id()"
    )

    d = "facility_drawdowns"
    statuses = ", ".join(f"'{s}'" for s in STATUSES)
    op.create_table(
        d,
        sa.Column("facility_id", sa.Uuid(), nullable=False),
        sa.Column("amount", MONEY, nullable=False),
        sa.Column("currency", sa.String(length=3), nullable=False),
        sa.Column("drawn_on", sa.Date(), nullable=False),
        sa.Column("due_on", sa.Date(), nullable=True),
        sa.Column("repaid_on", sa.Date(), nullable=True),
        sa.Column("reference", sa.String(length=120), nullable=True),
        sa.Column("shipment_id", sa.Uuid(), nullable=True),
        sa.Column("bank_submission_id", sa.Uuid(), nullable=True),
        sa.Column("status", sa.String(length=12), nullable=False),
        sa.Column("id", sa.Uuid(), nullable=False),
        sa.Column("tenant_id", sa.Uuid(), nullable=False),
        *_timestamps(),
        sa.Column("version", sa.Integer(), nullable=False),
        sa.CheckConstraint(f"status IN ({statuses})", name=op.f(f"ck_{d}_status_valid")),
        sa.CheckConstraint("currency ~ '^[A-Z]{3}$'", name=op.f(f"ck_{d}_currency_format")),
        sa.CheckConstraint("amount > 0", name=op.f(f"ck_{d}_amount_positive")),
        sa.CheckConstraint(
            "due_on IS NULL OR due_on >= drawn_on", name=op.f(f"ck_{d}_due_not_before_drawn")
        ),
        sa.CheckConstraint(
            "repaid_on IS NULL OR repaid_on >= drawn_on", name=op.f(f"ck_{d}_repaid_not_before")
        ),
        sa.CheckConstraint(
            "(status = 'repaid') = (repaid_on IS NOT NULL)", name=op.f(f"ck_{d}_repaid_has_date")
        ),
        sa.ForeignKeyConstraint(
            ["facility_id"],
            ["bank_facilities.id"],
            name=op.f(f"fk_{d}_facility_id_bank_facilities"),
            ondelete="RESTRICT",
        ),
        sa.ForeignKeyConstraint(
            ["shipment_id"],
            ["shipments.id"],
            name=op.f(f"fk_{d}_shipment_id_shipments"),
            ondelete="RESTRICT",
        ),
        sa.ForeignKeyConstraint(
            ["bank_submission_id"],
            ["bank_submissions.id"],
            name=op.f(f"fk_{d}_bank_submission_id_bank_submissions"),
            ondelete="RESTRICT",
        ),
        sa.PrimaryKeyConstraint("id", name=op.f(f"pk_{d}")),
    )
    op.create_index(op.f(f"ix_{d}_tenant_id"), d, ["tenant_id"])
    op.create_index(op.f(f"ix_{d}_facility_id"), d, ["facility_id"])
    op.create_index(op.f(f"ix_{d}_shipment_id"), d, ["shipment_id"])
    op.create_index(op.f(f"ix_{d}_bank_submission_id"), d, ["bank_submission_id"])
    op.create_index(
        "ix_facility_drawdowns_facility", d, ["tenant_id", "facility_id", "drawn_on", "id"]
    )
    op.create_index("ix_facility_drawdowns_due", d, ["tenant_id", "status", "due_on"])

    for table in NEW_TABLES:
        for stmt in tenant_rls_sql(table):
            op.execute(stmt)


def downgrade() -> None:
    # What the feature wrote elsewhere goes with it.
    _unforced("timers", f"DELETE FROM timers WHERE kind = '{TIMER_KIND}'")
    _unforced(
        "notifications", f"DELETE FROM notifications WHERE subject_type = '{FACILITY_SUBJECT}'"
    )

    op.drop_index("ix_facility_drawdowns_due", table_name="facility_drawdowns")
    op.drop_index("ix_facility_drawdowns_facility", table_name="facility_drawdowns")
    op.drop_index(op.f("ix_facility_drawdowns_bank_submission_id"), table_name="facility_drawdowns")
    op.drop_index(op.f("ix_facility_drawdowns_shipment_id"), table_name="facility_drawdowns")
    op.drop_index(op.f("ix_facility_drawdowns_facility_id"), table_name="facility_drawdowns")
    op.drop_index(op.f("ix_facility_drawdowns_tenant_id"), table_name="facility_drawdowns")
    op.drop_table("facility_drawdowns")

    op.execute("DROP TRIGGER IF EXISTS trg_bank_facilities_entity ON bank_facilities")
    op.drop_index("ix_bank_facilities_kind", table_name="bank_facilities")
    op.drop_index("ix_bank_facilities_bank", table_name="bank_facilities")
    op.drop_index(op.f("ix_bank_facilities_entity_id"), table_name="bank_facilities")
    op.drop_index(op.f("ix_bank_facilities_tenant_id"), table_name="bank_facilities")
    op.drop_table("bank_facilities")
