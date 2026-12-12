"""Regulatory watch: the `regulatory_watch` AI switch

Revision ID: 0915
Revises: 0912
Create Date: 2026-12-12

Written by hand (#169, ADR 0269). The regulatory-watch tables already exist (0615); this only
widens `ai_feature_settings.feature` from what the database allows *now* (other branches widen it
too), as in 0736. The downgrade deletes the settings rows that use `regulatory_watch` and removes
exactly that value from the CHECK (values other modules added stay).
"""

from __future__ import annotations

import re
from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

revision: str = "0915"
down_revision: str | None = "0912"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None

FEATURE = "regulatory_watch"
TABLE, COLUMN = "ai_feature_settings", "feature"
NAME = f"ck_{TABLE}_{COLUMN}_valid"


def _live_values() -> tuple[str, ...]:
    definition = str(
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
    return tuple(dict.fromkeys(re.findall(r"'([^']+)'", definition)))


def _set(values: Sequence[str]) -> None:
    listed = ", ".join(f"'{v}'" for v in values)
    op.execute(f"ALTER TABLE {TABLE} DROP CONSTRAINT IF EXISTS {NAME}")
    op.execute(f"ALTER TABLE {TABLE} ADD CONSTRAINT {NAME} CHECK ({COLUMN} IN ({listed}))")


def upgrade() -> None:
    current = _live_values()
    if FEATURE not in current:
        _set((*current, FEATURE))


def downgrade() -> None:
    op.execute(f"ALTER TABLE {TABLE} NO FORCE ROW LEVEL SECURITY")
    op.execute(f"DELETE FROM {TABLE} WHERE {COLUMN} = '{FEATURE}'")
    op.execute(f"ALTER TABLE {TABLE} FORCE ROW LEVEL SECURITY")
    current = _live_values()
    if FEATURE in current:
        _set(tuple(v for v in current if v != FEATURE))
