"""document templates keep the designer's layout as data

Revision ID: 0881
Revises: 0872
Create Date: 2026-12-11

Ticket #333. `document_templates` gains `layout` (jsonb) and `layout_version`; when a layout is set the
template `source` is generated from it. Both are null for hand-written templates, which are untouched.
"""

from __future__ import annotations

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects import postgresql

revision: str = "0881"
down_revision: str | None = "0872"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None

CHECK = "ck_document_templates_layout_version_with_layout"


def upgrade() -> None:
    op.add_column("document_templates", sa.Column("layout", postgresql.JSONB(), nullable=True))
    op.add_column("document_templates", sa.Column("layout_version", sa.Integer(), nullable=True))
    op.create_check_constraint(
        CHECK, "document_templates", "(layout IS NULL) = (layout_version IS NULL)"
    )


def downgrade() -> None:
    op.drop_constraint(CHECK, "document_templates", type_="check")
    op.drop_column("document_templates", "layout_version")
    op.drop_column("document_templates", "layout")
