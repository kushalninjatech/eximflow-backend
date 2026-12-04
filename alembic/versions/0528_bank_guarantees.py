"""bank guarantees and standby LCs: the instrument, its events, and the new record subject

Revision ID: 0528
Revises: 0520
Create Date: 2026-12-05

Written by hand (#284, BM-130).

`down_revision` is "0520", not the "0075" the ticket reserved: "0075" was the head when the ticket
was written and the chain has moved on; one head on the branch (ADR 0006).

- New tenant tables (forced RLS): `bank_guarantees` (entity-scoped, ADR 0130: the
  `set_entity_id` trigger fills the entity; at most one linked record) and
  `bank_guarantee_events` (reduction, claim, release, extension; append-only).
- Record subjects gain `bank_guarantee` on comments, file links, interactions, outbound messages,
  message templates and desk cases. The subject CHECKs are read from the catalog and extended, so
  this composes with other migrations that add subjects in either order; the downgrade removes
  only this value (and what was recorded about guarantees).

FORCE ROW LEVEL SECURITY hides rows even from the owner, so the downgrade's clean-up lifts it for
its statements inside this migration's transaction and puts it back.
"""

from __future__ import annotations

import re
from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

from app.db.rls import tenant_rls_sql

revision: str = "0528"
down_revision: str | None = "0520"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None

NEW_TABLES = ("bank_guarantees", "bank_guarantee_events")
NEW_SUBJECT = "bank_guarantee"
TIMER_KIND = "guarantee_deadline"
SUBJECT_TABLES = ("comments", "file_links", "interactions", "outbound_messages", "desk_cases")
# Tables whose subject is optional (message templates).
NULLABLE_SUBJECT_TABLES = ("message_templates",)
MONEY = sa.Numeric(precision=18, scale=4)
DIRECTIONS = ("issued", "received")
INSTRUMENTS = ("guarantee", "standby_lc")
PURPOSES = (
    "advance_payment",
    "performance",
    "bid",
    "customs",
    "payment",
    "warranty",
    "other",
)
RULES = ("urdg_758", "isp98", "ucp600", "local_law", "none")
STATUSES = ("draft", "active", "reduced", "claimed", "released", "expired", "cancelled")
EVENT_KINDS = ("reduction", "claim", "release", "extension")
RESULTS = ("paid", "refused", "pending")


def _in(column: str, values: Sequence[str]) -> str:
    listed = ", ".join(f"'{v}'" for v in values)
    return f"{column} IN ({listed})"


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


def _fk(
    table: str, column: str, target: str, ondelete: str = "RESTRICT"
) -> sa.ForeignKeyConstraint:
    return sa.ForeignKeyConstraint(
        [column],
        [f"{target}.id"],
        name=op.f(f"fk_{table}_{column}_{target}"),
        ondelete=ondelete,
    )


def upgrade() -> None:
    t = "bank_guarantees"
    op.create_table(
        t,
        sa.Column("direction", sa.String(length=16), nullable=False),
        sa.Column("instrument", sa.String(length=16), nullable=False),
        sa.Column("purpose", sa.String(length=24), nullable=False),
        sa.Column("rules", sa.String(length=16), nullable=False),
        sa.Column("amount", MONEY, nullable=False),
        sa.Column("currency", sa.String(length=3), nullable=False),
        sa.Column("issue_date", sa.Date(), nullable=False),
        sa.Column("expiry_date", sa.Date(), nullable=False),
        sa.Column("claim_period_end", sa.Date(), nullable=True),
        sa.Column("applicant_id", sa.Uuid(), nullable=False),
        sa.Column("beneficiary_id", sa.Uuid(), nullable=False),
        sa.Column("issuing_bank_id", sa.Uuid(), nullable=False),
        sa.Column("our_ref", sa.String(length=64), nullable=True),
        sa.Column("bank_ref", sa.String(length=64), nullable=True),
        sa.Column("sales_order_id", sa.Uuid(), nullable=True),
        sa.Column("purchase_order_id", sa.Uuid(), nullable=True),
        sa.Column("lc_id", sa.Uuid(), nullable=True),
        sa.Column("customs_declaration_id", sa.Uuid(), nullable=True),
        sa.Column("status", sa.String(length=16), nullable=False),
        sa.Column("status_reason", sa.Text(), nullable=True),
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
        sa.CheckConstraint(_in("direction", DIRECTIONS), name=op.f(f"ck_{t}_direction_valid")),
        sa.CheckConstraint(_in("instrument", INSTRUMENTS), name=op.f(f"ck_{t}_instrument_valid")),
        sa.CheckConstraint(_in("purpose", PURPOSES), name=op.f(f"ck_{t}_purpose_valid")),
        sa.CheckConstraint(_in("rules", RULES), name=op.f(f"ck_{t}_rules_valid")),
        sa.CheckConstraint(_in("status", STATUSES), name=op.f(f"ck_{t}_status_valid")),
        sa.CheckConstraint("currency ~ '^[A-Z]{3}$'", name=op.f(f"ck_{t}_currency_format")),
        sa.CheckConstraint("amount > 0", name=op.f(f"ck_{t}_amount_positive")),
        sa.CheckConstraint(
            "expiry_date >= issue_date", name=op.f(f"ck_{t}_expiry_not_before_issue")
        ),
        sa.CheckConstraint(
            "claim_period_end IS NULL OR claim_period_end >= issue_date",
            name=op.f(f"ck_{t}_claim_period_not_before_issue"),
        ),
        sa.CheckConstraint(
            "num_nonnulls(sales_order_id, purchase_order_id, lc_id, customs_declaration_id) <= 1",
            name=op.f(f"ck_{t}_one_linked_record"),
        ),
        _fk(t, "applicant_id", "parties"),
        _fk(t, "beneficiary_id", "parties"),
        _fk(t, "issuing_bank_id", "parties"),
        _fk(t, "sales_order_id", "sales_orders"),
        _fk(t, "purchase_order_id", "purchase_orders"),
        _fk(t, "lc_id", "letters_of_credit"),
        _fk(t, "customs_declaration_id", "customs_declarations"),
        _fk(t, "entity_id", "legal_entities"),
        sa.PrimaryKeyConstraint("id", name=op.f(f"pk_{t}")),
    )
    for column in (
        "tenant_id",
        "entity_id",
        "applicant_id",
        "beneficiary_id",
        "issuing_bank_id",
        "sales_order_id",
        "purchase_order_id",
        "lc_id",
        "customs_declaration_id",
    ):
        op.create_index(op.f(f"ix_{t}_{column}"), t, [column])
    op.create_index("ix_bank_guarantees_status", t, ["tenant_id", "status", "expiry_date"])
    op.create_index("ix_bank_guarantees_created", t, ["tenant_id", "created_at", "id"])
    # The legal entity comes from the record the guarantee secures, else the caller's chosen
    # entity, else the workspace default (ADR 0130 §2).
    op.execute(
        f"CREATE TRIGGER trg_{t}_entity BEFORE INSERT ON {t} "
        "FOR EACH ROW EXECUTE FUNCTION set_entity_id("
        "'sales_orders', 'sales_order_id', 'purchase_orders', 'purchase_order_id', "
        "'letters_of_credit', 'lc_id', 'customs_declarations', 'customs_declaration_id')"
    )

    e = "bank_guarantee_events"
    op.create_table(
        e,
        sa.Column("guarantee_id", sa.Uuid(), nullable=False),
        sa.Column("kind", sa.String(length=16), nullable=False),
        sa.Column("on_date", sa.Date(), nullable=False),
        sa.Column("amount", MONEY, nullable=True),
        sa.Column("result", sa.String(length=16), nullable=True),
        sa.Column("note", sa.Text(), nullable=True),
        sa.Column(
            "created_at",
            sa.DateTime(timezone=True),
            server_default=sa.text("now()"),
            nullable=False,
        ),
        sa.Column("created_by", sa.Uuid(), nullable=True),
        sa.Column("id", sa.Uuid(), nullable=False),
        sa.Column("tenant_id", sa.Uuid(), nullable=False),
        sa.CheckConstraint(_in("kind", EVENT_KINDS), name=op.f(f"ck_{e}_kind_valid")),
        sa.CheckConstraint(
            f"result IS NULL OR {_in('result', RESULTS)}", name=op.f(f"ck_{e}_result_valid")
        ),
        sa.CheckConstraint("amount IS NULL OR amount > 0", name=op.f(f"ck_{e}_amount_positive")),
        _fk(e, "guarantee_id", "bank_guarantees"),
        sa.PrimaryKeyConstraint("id", name=op.f(f"pk_{e}")),
    )
    op.create_index(op.f(f"ix_{e}_tenant_id"), e, ["tenant_id"])
    op.create_index(op.f(f"ix_{e}_guarantee_id"), e, ["guarantee_id"])
    op.create_index(
        "ix_bank_guarantee_events_guarantee", e, ["tenant_id", "guarantee_id", "created_at"]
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
    # What was recorded about guarantees goes with them.
    for table in (*SUBJECT_TABLES, *NULLABLE_SUBJECT_TABLES):
        _unforced(table, f"DELETE FROM {table} WHERE subject_type = '{NEW_SUBJECT}'")
        _set_subjects(table, [s for s in _subjects(table) if s != NEW_SUBJECT])
    _unforced("tasks", f"DELETE FROM tasks WHERE record_type = '{NEW_SUBJECT}'")
    _unforced("timers", f"DELETE FROM timers WHERE kind = '{TIMER_KIND}'")
    _unforced("notifications", f"DELETE FROM notifications WHERE subject_type = '{NEW_SUBJECT}'")

    op.drop_index("ix_bank_guarantee_events_guarantee", table_name="bank_guarantee_events")
    op.drop_index(op.f("ix_bank_guarantee_events_guarantee_id"), table_name="bank_guarantee_events")
    op.drop_index(op.f("ix_bank_guarantee_events_tenant_id"), table_name="bank_guarantee_events")
    op.drop_table("bank_guarantee_events")

    op.execute("DROP TRIGGER IF EXISTS trg_bank_guarantees_entity ON bank_guarantees")
    op.drop_index("ix_bank_guarantees_created", table_name="bank_guarantees")
    op.drop_index("ix_bank_guarantees_status", table_name="bank_guarantees")
    for column in (
        "customs_declaration_id",
        "lc_id",
        "purchase_order_id",
        "sales_order_id",
        "issuing_bank_id",
        "beneficiary_id",
        "applicant_id",
        "entity_id",
        "tenant_id",
    ):
        op.drop_index(op.f(f"ix_bank_guarantees_{column}"), table_name="bank_guarantees")
    op.drop_table("bank_guarantees")
