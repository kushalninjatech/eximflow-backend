"""import LC presentations received: the table, and the never-automatic accept_lc_discrepancies

Revision ID: 0614
Revises: 0610
Create Date: 2026-12-09

ADR 0397 §9 (#350, BM-128).

- New tenant table `lc_presentations_received` (forced RLS, entity-scoped like `bank_guarantees`:
  the `set_entity_id` trigger takes the entity from the LC): one row per presentation notice our
  bank sends under an applicant LC, with the discrepancies it lists, our decision and the payable.
- Approvals and autonomy policies learn the never-automatic action `accept_lc_discrepancies`: the
  action-type CHECKs are extended from their live values, and the action joins the never-automatic
  lists of `ck_approvals_auto_only_when_allowed` and `ck_autonomy_policies_never_automatic` by
  rewriting their live definitions (the pattern of migration 0498), so this composes with other
  migrations that add action types in either order.

The downgrade refuses while any presentation or `accept_lc_discrepancies` approval exists (no
silent data loss), then removes exactly what this migration added. FORCE ROW LEVEL SECURITY hides
rows even from the owner, so the counts and clean-ups lift it inside this migration's transaction
and put it back.
"""

from __future__ import annotations

import re
from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects import postgresql

from app.db.rls import tenant_rls_sql

revision: str = "0614"
down_revision: str | None = "0610"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None

TABLE = "lc_presentations_received"
STATUSES = ("received", "under_review", "accepted", "refused", "payable", "paid", "cancelled")
ACTION = "accept_lc_discrepancies"
TIMER_KIND = "lc_presentation_received.decision_due"
ACTION_CHECKS = (("approvals", "action_type"), ("autonomy_policies", "action_type"))
# CHECKs that carry the never-automatic list (migrations 0012, 0026, 0498), rebuilt in their exact
# form around the list the database holds now.
SENSITIVE = "'government', 'new_recipient'"
NEVER_CHECKS: dict[tuple[str, str], str] = {
    ("approvals", "ck_approvals_auto_only_when_allowed"): (
        "autonomy_policy_id IS NULL OR (action_type NOT IN ({never}) AND "
        f"(recipient_class IS NULL OR recipient_class NOT IN ({SENSITIVE})) AND NOT first_contact)"
    ),
    ("autonomy_policies", "ck_autonomy_policies_never_automatic"): (
        "level = 'always_ask' OR (action_type NOT IN ({never}) "
        f"AND recipient_class NOT IN ({SENSITIVE}))"
    ),
}
# Names the model's naming convention gives (long ones are shortened with a hash).
FK_LC = "fk_lc_presentations_received_letter_of_credit_id_letter_1fd3"
FK_PAYMENT = "fk_lc_presentations_received_outgoing_payment_id_outgoi_9019"


def _in(values: Sequence[str]) -> str:
    return ", ".join(f"'{v}'" for v in values)


def _name(table: str, column: str) -> str:
    return f"ck_{table}_{column}_valid"


def _definition(table: str, name: str) -> str:
    return str(
        op.get_bind()
        .execute(
            sa.text(
                "SELECT pg_get_constraintdef(oid) FROM pg_constraint "
                "WHERE conname = :name AND conrelid = CAST(:table AS regclass)"
            ),
            {"name": name, "table": table},
        )
        .scalar_one()
    )


def _live_values(table: str, column: str) -> tuple[str, ...]:
    """The values the column's CHECK allows today (whatever migrations ran before)."""
    return tuple(dict.fromkeys(re.findall(r"'([^']+)'", _definition(table, _name(table, column)))))


def _set(table: str, column: str, values: Sequence[str]) -> None:
    op.execute(f"ALTER TABLE {table} DROP CONSTRAINT IF EXISTS {_name(table, column)}")
    op.execute(
        f"ALTER TABLE {table} ADD CONSTRAINT {_name(table, column)} "
        f"CHECK ({column} IN ({_in(values)}))"
    )


def _replace(table: str, name: str, expression: str) -> None:
    op.execute(f"ALTER TABLE {table} DROP CONSTRAINT {name}")
    op.execute(f"ALTER TABLE {table} ADD CONSTRAINT {name} CHECK ({expression})")


def _never_list(table: str, name: str) -> tuple[str, ...]:
    """The action types the CHECK keeps from running on their own today: the quoted values
    between `action_type` and `recipient_class` in its live definition."""
    definition = _definition(table, name)
    part = definition.split("action_type", 1)[1].split("recipient_class", 1)[0]
    return tuple(dict.fromkeys(re.findall(r"'([^']+)'", part)))


def _unforced(table: str, statement: str) -> None:
    """A statement over every workspace's rows: FORCE RLS is lifted for it, inside this
    migration's transaction."""
    op.execute(f"ALTER TABLE {table} NO FORCE ROW LEVEL SECURITY")
    op.execute(statement)
    op.execute(f"ALTER TABLE {table} FORCE ROW LEVEL SECURITY")


def _count(table: str, where: str = "TRUE") -> int:
    op.execute(f"ALTER TABLE {table} NO FORCE ROW LEVEL SECURITY")
    count = int(
        op.get_bind().execute(sa.text(f"SELECT count(*) FROM {table} WHERE {where}")).scalar_one()
    )
    op.execute(f"ALTER TABLE {table} FORCE ROW LEVEL SECURITY")
    return count


def upgrade() -> None:
    t = TABLE
    op.create_table(
        t,
        sa.Column("letter_of_credit_id", sa.Uuid(), nullable=False),
        sa.Column("reference", sa.String(length=64), nullable=False),
        sa.Column("notified_on", sa.Date(), nullable=False),
        sa.Column("amount", sa.Numeric(precision=18, scale=4), nullable=False),
        sa.Column("currency", sa.String(length=3), nullable=False),
        sa.Column(
            "documents",
            postgresql.JSONB(astext_type=sa.Text()),
            server_default=sa.text("'[]'::jsonb"),
            nullable=False,
        ),
        sa.Column(
            "discrepancies",
            postgresql.JSONB(astext_type=sa.Text()),
            server_default=sa.text("'[]'::jsonb"),
            nullable=False,
        ),
        sa.Column("decision_due_on", sa.Date(), nullable=True),
        sa.Column("status", sa.String(length=16), nullable=False),
        sa.Column("decision_reason", sa.Text(), nullable=True),
        sa.Column("decided_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("decided_by", sa.Uuid(), nullable=True),
        sa.Column("approval_id", sa.Uuid(), nullable=True),
        sa.Column("due_date", sa.Date(), nullable=True),
        sa.Column("outgoing_payment_id", sa.Uuid(), nullable=True),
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
        sa.Column("version", sa.Integer(), nullable=False),
        sa.CheckConstraint(f"status IN ({_in(STATUSES)})", name=op.f(f"ck_{t}_status_valid")),
        sa.CheckConstraint("amount > 0", name=op.f(f"ck_{t}_amount_positive")),
        sa.CheckConstraint("currency ~ '^[A-Z]{3}$'", name=op.f(f"ck_{t}_currency_format")),
        sa.CheckConstraint(
            "status NOT IN ('refused', 'cancelled') OR decision_reason IS NOT NULL",
            name=op.f(f"ck_{t}_reason_when_ended"),
        ),
        sa.CheckConstraint(
            "status NOT IN ('payable', 'paid') OR due_date IS NOT NULL",
            name=op.f(f"ck_{t}_due_when_payable"),
        ),
        sa.CheckConstraint(
            "status NOT IN ('payable', 'paid') OR outgoing_payment_id IS NOT NULL",
            name=op.f(f"ck_{t}_payment_when_payable"),
        ),
        sa.ForeignKeyConstraint(
            ["letter_of_credit_id"],
            ["letters_of_credit.id"],
            name=op.f(FK_LC),
            ondelete="RESTRICT",
        ),
        sa.ForeignKeyConstraint(
            ["approval_id"],
            ["approvals.id"],
            name=op.f(f"fk_{t}_approval_id_approvals"),
            ondelete="RESTRICT",
        ),
        sa.ForeignKeyConstraint(
            ["outgoing_payment_id"],
            ["outgoing_payments.id"],
            name=op.f(FK_PAYMENT),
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
    op.create_index(
        "ix_lc_presentations_received_lc", t, ["tenant_id", "letter_of_credit_id", "notified_on"]
    )
    op.create_index(
        "uq_lc_presentations_received_reference",
        t,
        ["tenant_id", "letter_of_credit_id", "reference"],
        unique=True,
        postgresql_where=sa.text("status <> 'cancelled'"),
    )
    op.create_index(
        "uq_lc_presentations_received_payment",
        t,
        ["tenant_id", "outgoing_payment_id"],
        unique=True,
        postgresql_where=sa.text("outgoing_payment_id IS NOT NULL"),
    )
    # The legal entity is the LC's (ADR 0130).
    op.execute(
        f"CREATE TRIGGER trg_{t}_entity BEFORE INSERT ON {t} "
        "FOR EACH ROW EXECUTE FUNCTION set_entity_id('letters_of_credit', 'letter_of_credit_id')"
    )
    for stmt in tenant_rls_sql(t):
        op.execute(stmt)

    for table, column in ACTION_CHECKS:
        current = _live_values(table, column)
        if ACTION not in current:
            _set(table, column, (*current, ACTION))
    for (table, name), expression in NEVER_CHECKS.items():
        never = _never_list(table, name)
        if ACTION not in never:
            _replace(table, name, expression.format(never=_in((*never, ACTION))))


def downgrade() -> None:
    presentations = _count(TABLE)
    approvals = _count("approvals", f"action_type = '{ACTION}'")
    if presentations or approvals:
        raise RuntimeError(
            f"Migration 0614 can't be downgraded: {presentations} LC presentation(s) received and "
            f"{approvals} '{ACTION}' approval(s) exist. Remove them first; nothing was changed."
        )

    # What only this migration allows goes first, then exactly that value leaves the constraints
    # (values other modules added stay).
    _unforced("autonomy_policies", f"DELETE FROM autonomy_policies WHERE action_type = '{ACTION}'")
    _unforced("timers", f"DELETE FROM timers WHERE kind = '{TIMER_KIND}'")
    for (table, name), expression in NEVER_CHECKS.items():
        never = _never_list(table, name)
        if ACTION in never:
            _replace(
                table, name, expression.format(never=_in(tuple(v for v in never if v != ACTION)))
            )
    for table, column in ACTION_CHECKS:
        _set(table, column, tuple(v for v in _live_values(table, column) if v != ACTION))

    op.execute(f"DROP TRIGGER IF EXISTS trg_{TABLE}_entity ON {TABLE}")
    op.drop_index("uq_lc_presentations_received_payment", table_name=TABLE)
    op.drop_index("uq_lc_presentations_received_reference", table_name=TABLE)
    op.drop_index("ix_lc_presentations_received_lc", table_name=TABLE)
    op.drop_index(op.f(f"ix_{TABLE}_entity_id"), table_name=TABLE)
    op.drop_index(op.f(f"ix_{TABLE}_tenant_id"), table_name=TABLE)
    op.drop_table(TABLE)
