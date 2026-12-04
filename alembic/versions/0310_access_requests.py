"""access requests: the `access_request` notification kind

Revision ID: 0310
Revises: 0499
Create Date: 2026-12-04

A member who opens a page their role does not allow can ask the workspace's owners and admins for
access (ST-03). No new table: the request is a domain event (`access.requested`) and a rule turns
it into notifications. Only the notification kind CHECK changes. Like every migration that changes
a shared CHECK list (0070, 0075), it extends the live constraint, so a kind another branch added
from the same parent survives, and the downgrade removes only its own value and its rows.
"""

from __future__ import annotations

import re
from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

revision: str = "0310"
down_revision: str | None = "0499"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None

TABLE = "notifications"
COLUMN = "kind"
NEW_KIND = "access_request"


def _name() -> str:
    return f"ck_{TABLE}_{COLUMN}_valid"


def _live_values() -> tuple[str, ...]:
    """The values the column's CHECK allows today (whatever migrations ran before)."""
    definition = (
        op.get_bind()
        .execute(
            sa.text(
                "SELECT pg_get_constraintdef(oid) FROM pg_constraint "
                "WHERE conname = :name AND conrelid = CAST(:table AS regclass)"
            ),
            {"name": _name(), "table": TABLE},
        )
        .scalar_one()
    )
    return tuple(dict.fromkeys(re.findall(r"'([^']+)'", str(definition))))


def _set(values: Sequence[str]) -> None:
    allowed = ", ".join(f"'{v}'" for v in values)
    op.execute(f"ALTER TABLE {TABLE} DROP CONSTRAINT IF EXISTS {_name()}")
    op.execute(f"ALTER TABLE {TABLE} ADD CONSTRAINT {_name()} CHECK ({COLUMN} IN ({allowed}))")


def upgrade() -> None:
    current = _live_values()
    _set((*current, *(v for v in (NEW_KIND,) if v not in current)))


def downgrade() -> None:
    op.execute(f"ALTER TABLE {TABLE} NO FORCE ROW LEVEL SECURITY")
    op.execute(f"DELETE FROM {TABLE} WHERE {COLUMN} = '{NEW_KIND}'")
    op.execute(f"ALTER TABLE {TABLE} FORCE ROW LEVEL SECURITY")
    _set(tuple(v for v in _live_values() if v != NEW_KIND))
