"""tracking: allow `shipsgo` as a provider name (ADR 0415)

Revision ID: 0587
Revises: 0586
Create Date: 2026-12-06

Written by hand (#321). `TrackingProviderName` gains `shipsgo`; the three CHECK constraints that
mirror it (ADR 0006) on `tracking_subscriptions`, `tracking_events` and `vessel_positions` are
widened. Downgrade is only possible while no row names `shipsgo` (the constraint would refuse it):
those rows are deleted first, as they cannot be read without the adapter.
"""

from __future__ import annotations

from collections.abc import Sequence

from alembic import op

revision: str = "0587"
down_revision: str | None = "0586"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None

TABLES = ("tracking_subscriptions", "tracking_events", "vessel_positions")
OLD = "'terminal49', 'dcsa', 'fake'"
NEW = "'terminal49', 'dcsa', 'fake', 'shipsgo'"


def _swap(values: str) -> None:
    for table in TABLES:
        name = f"ck_{table}_provider_valid"
        op.execute(f"ALTER TABLE {table} DROP CONSTRAINT {name}")
        op.execute(f"ALTER TABLE {table} ADD CONSTRAINT {name} CHECK (provider IN ({values}))")


def upgrade() -> None:
    _swap(NEW)


def downgrade() -> None:
    for table in TABLES:
        op.execute(f"ALTER TABLE {table} NO FORCE ROW LEVEL SECURITY")
        op.execute(f"DELETE FROM {table} WHERE provider = 'shipsgo'")
        op.execute(f"ALTER TABLE {table} FORCE ROW LEVEL SECURITY")
    _swap(OLD)
