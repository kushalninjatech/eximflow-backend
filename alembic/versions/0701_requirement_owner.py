"""requirement owner: every enquiry has an owner, the member who handles it

Revision ID: 0701
Revises: 0615
Create Date: 2026-12-09

Written by hand (ticket #653).

Decisions (orchestrator, 2026-12-09):
- `requirements.owner_user_id` (uuid, NULL), FK `users.id` ON DELETE SET NULL, index
  `ix_requirements_owner (tenant_id, owner_user_id)`. No backfill: existing enquiries stay
  unassigned.
- Default on create: the body's `owner_user_id` when sent (`null` = unassigned); else the creating
  member when a person creates it; else none. Lead intake passes the source's default owner.
- A non-null owner must be an active member of the workspace (422 `owner_not_member`).
- Every owner change appends `requirement.owner_changed`; the new owner gets an in-app
  `enquiry_assigned` notification (email on by default). System-created enquiries (leads) emit no
  owner event: `lead_received` already tells the owner.
- Filter `GET /orders/requirements?owner=me|none|<uuid>`.
- The owner may be changed on any enquiry that is not archived, a closed one included; every other
  field keeps the existing editable-status rule.
- `notifications.kind` gains `enquiry_assigned`: the CHECK is read from the catalog and extended,
  so it composes with other migrations that add kinds in either order (#651).

Downgrade deletes `enquiry_assigned` notifications, shrinks the CHECK, drops index, FK and column.
"""

from __future__ import annotations

import re
from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

revision: str = "0701"
down_revision: str | None = "0615"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None

NOTIFICATION_KIND = "enquiry_assigned"


def _name(table: str, column: str) -> str:
    return f"ck_{table}_{column}_valid"


def _live_values(table: str, column: str) -> list[str]:
    """The values the column's CHECK allows today (whatever migrations ran before)."""
    definition = (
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
    return list(dict.fromkeys(re.findall(r"'([^']+)'", str(definition))))


def _set(table: str, column: str, values: Sequence[str]) -> None:
    allowed = ", ".join(f"'{v}'" for v in values)
    op.execute(f"ALTER TABLE {table} DROP CONSTRAINT IF EXISTS {_name(table, column)}")
    op.execute(
        f"ALTER TABLE {table} ADD CONSTRAINT {_name(table, column)} CHECK ({column} IN ({allowed}))"
    )


def _extend(table: str, column: str, *added: str) -> None:
    current = _live_values(table, column)
    _set(table, column, [*current, *(v for v in added if v not in current)])


def _shrink(table: str, column: str, *removed: str) -> None:
    _set(table, column, [v for v in _live_values(table, column) if v not in removed])


def _unforced(table: str, *statements: str) -> None:
    """Statements over every tenant's rows: FORCE RLS hides them even from the owner, so it is
    lifted for these statements, inside the migration's transaction."""
    op.execute(f"ALTER TABLE {table} NO FORCE ROW LEVEL SECURITY")
    for statement in statements:
        op.execute(statement)
    op.execute(f"ALTER TABLE {table} FORCE ROW LEVEL SECURITY")


def upgrade() -> None:
    op.add_column("requirements", sa.Column("owner_user_id", sa.Uuid(), nullable=True))
    op.create_foreign_key(
        op.f("fk_requirements_owner_user_id_users"),
        "requirements",
        "users",
        ["owner_user_id"],
        ["id"],
        ondelete="SET NULL",
    )
    op.create_index("ix_requirements_owner", "requirements", ["tenant_id", "owner_user_id"])
    _extend("notifications", "kind", NOTIFICATION_KIND)


def downgrade() -> None:
    _unforced("notifications", f"DELETE FROM notifications WHERE kind = '{NOTIFICATION_KIND}'")
    _shrink("notifications", "kind", NOTIFICATION_KIND)
    op.drop_index("ix_requirements_owner", table_name="requirements")
    op.drop_constraint(
        op.f("fk_requirements_owner_user_id_users"), "requirements", type_="foreignkey"
    )
    op.drop_column("requirements", "owner_user_id")
