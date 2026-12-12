"""owner whatsapp channel: webhook source and service window

Revision ID: 0907
Revises: 0905
Create Date: 2026-12-12

Written by hand (ticket #124, owner channel on WhatsApp; tables from #108 / migration 0597).

- `webhook_events.source` CHECK gains `owner_whatsapp`: inbound owner messages are de-duplicated
  by provider message id in the global replay log, like every other signed webhook. Rebuilt from
  the live definition (other modules extend it too).
- `user_channels.last_inbound_at` (nullable): the member's last message from the linked number,
  for WhatsApp's 24-hour service window (free text inside it, templates outside).

The ticket expected no migration; the CHECK (ADR 0006: no Postgres enums) and the window need one.
The id is the one the orchestrator reassigned (0905 went to #314); the orchestrator re-chains it in the train.

Downgrade deletes the `owner_whatsapp` replay rows (bookkeeping only), rebuilds the CHECK without
the value and drops the column.
"""

from __future__ import annotations

import re
from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

revision: str = "0907"
down_revision: str | None = "0905"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None

EVENTS = "webhook_events"
SOURCE_CHECK = "ck_webhook_events_source_valid"
NEW_SOURCES = ("owner_whatsapp",)


def _sources() -> list[str]:
    """The values the source CHECK allows today, read from the catalog."""
    definition = (
        op.get_bind()
        .execute(
            sa.text(
                "SELECT pg_get_constraintdef(c.oid) FROM pg_constraint c"
                " WHERE c.conrelid = CAST(:table AS regclass) AND c.conname = :name"
            ),
            {"table": EVENTS, "name": SOURCE_CHECK},
        )
        .scalar_one()
    )
    return list(dict.fromkeys(re.findall(r"'([a-z0-9_]+)'", str(definition))))


def _set_sources(values: Sequence[str]) -> None:
    listed = ", ".join(f"'{v}'" for v in values)
    op.execute(f"ALTER TABLE {EVENTS} DROP CONSTRAINT {SOURCE_CHECK}")
    op.execute(f"ALTER TABLE {EVENTS} ADD CONSTRAINT {SOURCE_CHECK} CHECK (source IN ({listed}))")


def upgrade() -> None:
    sources = _sources()
    _set_sources([*sources, *(s for s in NEW_SOURCES if s not in sources)])
    op.add_column(
        "user_channels",
        sa.Column("last_inbound_at", sa.DateTime(timezone=True), nullable=True),
    )


def downgrade() -> None:
    op.drop_column("user_channels", "last_inbound_at")
    listed = ", ".join(f"'{s}'" for s in NEW_SOURCES)
    op.execute(f"DELETE FROM {EVENTS} WHERE source IN ({listed})")
    _set_sources([s for s in _sources() if s not in NEW_SOURCES])
