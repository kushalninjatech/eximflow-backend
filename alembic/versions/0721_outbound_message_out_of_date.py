"""outbound messages: which attachments were out of date when the message was sent

Revision ID: 0721
Revises: 0708
Create Date: 2026-12-10

Written by hand (ticket #681, ADR 0711).

`outbound_messages` gains `out_of_date_document_ids` (uuid[], default empty): the attached document
ids whose generated document was out of date when the person sent, kept so a later dispute can
tell. Existing messages start with an empty list. Downgrade drops the column.
"""

from __future__ import annotations

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects import postgresql

revision: str = "0721"
down_revision: str | None = "0708"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None

TABLE = "outbound_messages"


def upgrade() -> None:
    op.add_column(
        TABLE,
        sa.Column(
            "out_of_date_document_ids",
            postgresql.ARRAY(sa.Uuid()),
            server_default=sa.text("'{}'"),
            nullable=False,
        ),
    )


def downgrade() -> None:
    op.drop_column(TABLE, "out_of_date_document_ids")
