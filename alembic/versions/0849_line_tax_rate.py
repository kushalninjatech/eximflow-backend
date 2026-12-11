"""line tax rate: `tax_rate_pct` on shipment and sales order lines

Revision ID: 0849
Revises: 0845
Create Date: 2026-12-11

Ticket #640, ADR 0745.

`shipment_lines.tax_rate_pct` and `sales_order_lines.tax_rate_pct`: NUMERIC(7,4) NULL, the
indirect-tax rate (VAT, GST, sales tax) that applies to the line's goods in the seller's country,
in percent, whether or not tax is charged on the invoice. NULL = not stated; 0 = zero-rated or
exempt. Each gets the CHECK `tax_rate_pct_range` (0..100). Pack-neutral: the core never checks a
country's rate list.

Both tables already have row-level security; this adds a column only, so existing rows read NULL.
The downgrade drops the CHECKs and the columns (there is no data to move).
"""

from __future__ import annotations

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

revision: str = "0849"
down_revision: str | None = "0845"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None

TABLES = ("shipment_lines", "sales_order_lines")
COLUMN = "tax_rate_pct"


def upgrade() -> None:
    for table in TABLES:
        op.add_column(table, sa.Column(COLUMN, sa.Numeric(7, 4), nullable=True))
        op.create_check_constraint(
            op.f(f"ck_{table}_{COLUMN}_range"),
            table,
            f"{COLUMN} IS NULL OR ({COLUMN} >= 0 AND {COLUMN} <= 100)",
        )


def downgrade() -> None:
    for table in reversed(TABLES):
        op.drop_constraint(op.f(f"ck_{table}_{COLUMN}_range"), table, type_="check")
        op.drop_column(table, COLUMN)
