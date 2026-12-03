"""trade flow on orders and shipments: direct, re-export, transshipment, merchant trade

Revision ID: 0380
Revises: 0461
Create Date: 2026-12-03

ADR 0301. `sales_orders`, `purchase_orders` and `shipments` gain `trade_flow varchar(16) NOT NULL
DEFAULT 'direct'` with a CHECK of the four flows (named like the models' `enum_check`). Existing
rows take the server default, so every order and shipment that exists is `direct` (today's
behaviour). No new tables: the three tables keep their forced row-level security unchanged.

The downgrade drops the constraints and the columns (the flow of each record is lost).
"""

from __future__ import annotations

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

revision: str = "0380"
down_revision: str | None = "0461"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None

TABLES = ("sales_orders", "purchase_orders", "shipments")
FLOWS = ("direct", "re_export", "transshipment", "merchant")


def _in(values: Sequence[str]) -> str:
    return ", ".join(f"'{v}'" for v in values)


def upgrade() -> None:
    for table in TABLES:
        op.add_column(
            table,
            sa.Column(
                "trade_flow",
                sa.String(length=16),
                server_default=sa.text("'direct'"),
                nullable=False,
            ),
        )
        op.create_check_constraint(
            op.f(f"ck_{table}_trade_flow_valid"), table, f"trade_flow IN ({_in(FLOWS)})"
        )


def downgrade() -> None:
    for table in reversed(TABLES):
        op.drop_constraint(op.f(f"ck_{table}_trade_flow_valid"), table, type_="check")
        op.drop_column(table, "trade_flow")
