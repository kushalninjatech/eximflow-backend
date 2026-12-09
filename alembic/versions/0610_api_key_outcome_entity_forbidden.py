"""API key request log: the `entity_forbidden` outcome

Revision ID: 0610
Revises: 0603
Create Date: 2026-12-09

#617 (ADR 0146): a key whose `X-Entity-Id` names a legal entity outside its member's entities is
refused (403 `entity_forbidden`) after its request-log row is written; that row now records the
outcome `entity_forbidden` instead of `allowed`. The outcome CHECK of `api_key_requests` is
extended from the values the database allows *now* (the live-values pattern of migrations 0075
and 0498), so values other branches added stay.

The downgrade refuses while any request-log row holds `entity_forbidden` (rewriting it as
`allowed` would falsify the audit of key use), then removes exactly that value. FORCE ROW LEVEL
SECURITY hides rows even from the owner, so the count lifts it inside this migration's
transaction and puts it back.
"""

from __future__ import annotations

import re
from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

revision: str = "0610"
down_revision: str | None = "0603"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None

TABLE = "api_key_requests"
COLUMN = "outcome"
NAME = f"ck_{TABLE}_{COLUMN}_valid"
VALUE = "entity_forbidden"


def _live_values() -> tuple[str, ...]:
    """The values the outcome CHECK allows today (whatever migrations ran before)."""
    definition = (
        op.get_bind()
        .execute(
            sa.text(
                "SELECT pg_get_constraintdef(oid) FROM pg_constraint "
                "WHERE conname = :name AND conrelid = CAST(:table AS regclass)"
            ),
            {"name": NAME, "table": TABLE},
        )
        .scalar_one()
    )
    return tuple(dict.fromkeys(re.findall(r"'([^']+)'", str(definition))))


def _set(values: Sequence[str]) -> None:
    allowed = ", ".join(f"'{v}'" for v in values)
    op.execute(f"ALTER TABLE {TABLE} DROP CONSTRAINT IF EXISTS {NAME}")
    op.execute(f"ALTER TABLE {TABLE} ADD CONSTRAINT {NAME} CHECK ({COLUMN} IN ({allowed}))")


def _rows_with_value() -> int:
    op.execute(f"ALTER TABLE {TABLE} NO FORCE ROW LEVEL SECURITY")
    count = int(
        op.get_bind()
        .execute(sa.text(f"SELECT count(*) FROM {TABLE} WHERE {COLUMN} = :v"), {"v": VALUE})
        .scalar_one()
    )
    op.execute(f"ALTER TABLE {TABLE} FORCE ROW LEVEL SECURITY")
    return count


def upgrade() -> None:
    current = _live_values()
    if VALUE not in current:
        _set((*current, VALUE))


def downgrade() -> None:
    found = _rows_with_value()
    if found:
        raise RuntimeError(
            f"Migration 0610 can't be downgraded: {found} API key request-log row(s) record the "
            f"outcome '{VALUE}'. Rewriting them would falsify the audit of key use; remove them "
            "first."
        )
    _set(tuple(v for v in _live_values() if v != VALUE))
