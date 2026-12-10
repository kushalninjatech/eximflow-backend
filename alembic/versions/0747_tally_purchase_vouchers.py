"""tally purchase and payment vouchers: nine mapping columns, wider kind and source CHECKs

Revision ID: 0747
Revises: 0718
Create Date: 2026-12-11

Ticket #654, ADR 0732.

- `tally_settings`: purchase, expense and input-tax ledgers (plain, IGST, CGST, SGST), the supplier
  group and the purchase and payment voucher types (the last three `NOT NULL` with defaults).
- `tally_sync_items.kind` + `purchase_voucher`, `payment_voucher`; `source_type` + `vendor_bill`,
  `outgoing_payment`. The CHECKs are read from the catalog and extended, so this composes with
  other migrations that widen them in either order.

The downgrade deletes the items of the new kinds and sources (FORCE ROW LEVEL SECURITY is lifted
for the statement inside this migration's transaction and put back), narrows the CHECKs and drops
the columns.
"""

from __future__ import annotations

import re
from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

revision: str = "0747"
down_revision: str | None = "0718"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None

TABLE = "tally_sync_items"
SETTINGS = "tally_settings"
WIDENED = (
    ("kind", ("purchase_voucher", "payment_voucher")),
    ("source_type", ("vendor_bill", "outgoing_payment")),
)
NULLABLE_COLUMNS = (
    "purchase_ledger",
    "expense_ledger",
    "input_tax_ledger",
    "input_igst_ledger",
    "input_cgst_ledger",
    "input_sgst_ledger",
)
DEFAULTED_COLUMNS = (
    ("supplier_group", "Sundry Creditors"),
    ("purchase_voucher_type", "Purchase"),
    ("payment_voucher_type", "Payment"),
)


def _allowed(column: str) -> list[str]:
    definition = (
        op.get_bind()
        .execute(
            sa.text(
                "SELECT pg_get_constraintdef(c.oid) FROM pg_constraint c"
                " WHERE c.conrelid = CAST(:table AS regclass) AND c.conname = :name"
            ),
            {"table": TABLE, "name": f"ck_{TABLE}_{column}_valid"},
        )
        .scalar_one()
    )
    return list(dict.fromkeys(re.findall(r"'([a-z_]+)'", str(definition))))


def _set_allowed(column: str, values: Sequence[str]) -> None:
    name = f"ck_{TABLE}_{column}_valid"
    listed = ", ".join(f"'{v}'" for v in values)
    op.execute(f"ALTER TABLE {TABLE} DROP CONSTRAINT {name}")
    op.execute(f"ALTER TABLE {TABLE} ADD CONSTRAINT {name} CHECK ({column} IN ({listed}))")


def upgrade() -> None:
    for column in NULLABLE_COLUMNS:
        op.add_column(SETTINGS, sa.Column(column, sa.String(length=200), nullable=True))
    for column, default in DEFAULTED_COLUMNS:
        op.add_column(
            SETTINGS,
            sa.Column(
                column,
                sa.String(length=200),
                nullable=False,
                server_default=sa.text(f"'{default}'"),
            ),
        )
    for column, added in WIDENED:
        current = _allowed(column)
        _set_allowed(column, [*current, *(v for v in added if v not in current)])


def downgrade() -> None:
    kinds = "', '".join(WIDENED[0][1])
    sources = "', '".join(WIDENED[1][1])
    op.execute(f"ALTER TABLE {TABLE} NO FORCE ROW LEVEL SECURITY")
    # Items depend on each other (cancellations): clear the links to the rows going away first.
    op.execute(
        f"UPDATE {TABLE} SET depends_on_id = NULL WHERE depends_on_id IN"
        f" (SELECT id FROM {TABLE} WHERE kind IN ('{kinds}') OR source_type IN ('{sources}'))"
    )
    op.execute(f"DELETE FROM {TABLE} WHERE kind IN ('{kinds}') OR source_type IN ('{sources}')")
    op.execute(f"ALTER TABLE {TABLE} FORCE ROW LEVEL SECURITY")
    for column, added in WIDENED:
        _set_allowed(column, [v for v in _allowed(column) if v not in added])
    for column, _default in DEFAULTED_COLUMNS:
        op.drop_column(SETTINGS, column)
    for column in NULLABLE_COLUMNS:
        op.drop_column(SETTINGS, column)
