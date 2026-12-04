"""import LCs as applicant: role, purchase order and supplier links, application statuses

Revision ID: 0498
Revises: 0468
Create Date: 2026-12-04

ADR 0397 (BM-128). On `letters_of_credit`, a table with rows:

- `role` (`beneficiary` | `applicant`) arrives NOT NULL with a server default, so every existing
  LC is backfilled `beneficiary`; `purchase_order_id` (import PO) and `beneficiary_party_id` (the
  supplier) arrive NULL with RESTRICT foreign keys. CHECKs: only an applicant LC has those links,
  only a beneficiary LC has a sales order.
- `lc_number` becomes nullable: an application has no number until the bank issues it; a CHECK
  keeps it required for every beneficiary LC and for an applicant LC from `issued` on.
- The status CHECK gains `application_draft`, `applied`, `issued`, extended from the values the
  database allows *now* (the live-values pattern of migration 0075).
- Approvals and autonomy policies learn the never-automatic action `submit_lc_application`: the
  action-type CHECKs are extended from their live values, and the action is added to the
  never-automatic lists of `ck_approvals_auto_only_when_allowed` and
  `ck_autonomy_policies_never_automatic` by rewriting their live definitions.

The downgrade refuses while any applicant LC exists (it can't become a beneficiary LC), then removes
exactly what this migration added. FORCE ROW LEVEL SECURITY hides rows even from the owner, so the
statements that must see every workspace lift it inside this migration's transaction and put it
back.
"""

from __future__ import annotations

import re
from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

revision: str = "0498"
down_revision: str | None = "0468"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None

TABLE = "letters_of_credit"
STATUSES = ("application_draft", "applied", "issued")
ACTION = "submit_lc_application"
# Values this migration adds to CHECK constraints other modules extend too.
ADDED: dict[tuple[str, str], tuple[str, ...]] = {
    (TABLE, "status"): STATUSES,
    ("approvals", "action_type"): (ACTION,),
    ("autonomy_policies", "action_type"): (ACTION,),
}
# CHECKs that carry the never-automatic list (migrations 0012, 0026), rebuilt in their exact form
# around the list the database holds now.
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

ROLE_CHECKS = (
    ("role_valid", "role IN ('beneficiary', 'applicant')"),
    (
        "applicant_links",
        "role = 'applicant' OR (purchase_order_id IS NULL AND beneficiary_party_id IS NULL)",
    ),
    ("beneficiary_links", "role = 'beneficiary' OR sales_order_id IS NULL"),
    (
        "number_when_issued",
        "lc_number IS NOT NULL OR (role = 'applicant'"
        " AND status IN ('application_draft', 'applied', 'cancelled'))",
    ),
)
FOREIGN_KEYS = (
    ("purchase_order_id", "purchase_orders"),
    ("beneficiary_party_id", "parties"),
)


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


def _applicant_lcs() -> int:
    op.execute(f"ALTER TABLE {TABLE} NO FORCE ROW LEVEL SECURITY")
    count = int(
        op.get_bind()
        .execute(sa.text(f"SELECT count(*) FROM {TABLE} WHERE role = 'applicant'"))
        .scalar_one()
    )
    op.execute(f"ALTER TABLE {TABLE} FORCE ROW LEVEL SECURITY")
    return count


def upgrade() -> None:
    op.add_column(
        TABLE,
        sa.Column(
            "role", sa.String(length=12), server_default=sa.text("'beneficiary'"), nullable=False
        ),
    )
    for column, target in FOREIGN_KEYS:
        op.add_column(TABLE, sa.Column(column, sa.Uuid(), nullable=True))
        op.create_foreign_key(
            op.f(f"fk_{TABLE}_{column}_{target}"),
            TABLE,
            target,
            [column],
            ["id"],
            ondelete="RESTRICT",
        )
    op.alter_column(TABLE, "lc_number", existing_type=sa.String(length=35), nullable=True)

    for (table, column), values in ADDED.items():
        current = _live_values(table, column)
        _set(table, column, (*current, *(v for v in values if v not in current)))
    for name, expression in ROLE_CHECKS:
        op.create_check_constraint(op.f(f"ck_{TABLE}_{name}"), TABLE, expression)

    for (table, name), expression in NEVER_CHECKS.items():
        never = _never_list(table, name)
        if ACTION not in never:
            _replace(table, name, expression.format(never=_in((*never, ACTION))))


def downgrade() -> None:
    found = _applicant_lcs()
    if found:
        raise RuntimeError(
            f"Migration 0498 can't be downgraded: {found} applicant (import) LC(s) exist. They "
            "can't become beneficiary LCs; remove them first (cancelled ones count too)."
        )

    # Rows only the action added here allows go first, then exactly that value leaves the
    # constraints (values other modules added stay).
    _unforced("approvals", f"DELETE FROM approvals WHERE action_type = '{ACTION}'")
    _unforced("autonomy_policies", f"DELETE FROM autonomy_policies WHERE action_type = '{ACTION}'")
    for (table, name), expression in NEVER_CHECKS.items():
        never = _never_list(table, name)
        if ACTION in never:
            _replace(
                table, name, expression.format(never=_in(tuple(v for v in never if v != ACTION)))
            )

    for name, _ in reversed(ROLE_CHECKS):
        op.drop_constraint(op.f(f"ck_{TABLE}_{name}"), TABLE, type_="check")
    for (table, column), values in ADDED.items():
        _set(table, column, tuple(v for v in _live_values(table, column) if v not in values))

    op.alter_column(TABLE, "lc_number", existing_type=sa.String(length=35), nullable=False)
    for column, target in reversed(FOREIGN_KEYS):
        op.drop_constraint(op.f(f"fk_{TABLE}_{column}_{target}"), TABLE, type_="foreignkey")
        op.drop_column(TABLE, column)
    op.drop_column(TABLE, "role")
