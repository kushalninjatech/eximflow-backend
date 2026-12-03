"""saved views and view preferences accept every list page of the web app

Revision ID: 0300
Revises: 0352
Create Date: 2026-12-03

Written by hand (ticket #19).

`ViewPage` gains 32 list-page keys (`vendor-bills`, `sales-orders`, ...). The CHECKs on
`saved_views.page` and `view_preferences.page` are recreated as the live allowed values plus the
new keys, so values other modules added stay. The downgrade deletes the rows on the new keys
(owner role, row security switched off for that statement only, as migration 0075 does) and
recreates the CHECKs without exactly those keys. Row-level security is left as it is.
"""

from __future__ import annotations

import re
from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

revision: str = "0300"
down_revision: str | None = "0352"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None

TABLES = ("saved_views", "view_preferences")
NEW_PAGES: tuple[str, ...] = (
    "activity",
    "bank-submissions",
    "certificates",
    "claims",
    "customs-declarations",
    "documents",
    "forwards",
    "goods-receipts",
    "incentives",
    "invoices",
    "letters-of-credit",
    "licences",
    "price-lists",
    "products",
    "purchase-orders",
    "realisation-requests",
    "realisations",
    "receipts",
    "reminders",
    "remittances",
    "rfqs",
    "sales-enquiries",
    "sales-orders",
    "sales-pipeline",
    "sales-quotations",
    "screening",
    "scrips",
    "share-links",
    "stock",
    "tasks",
    "vendor-bills",
    "voice-notes",
)


def _name(table: str) -> str:
    return f"ck_{table}_page_valid"


def _live_values(table: str) -> tuple[str, ...]:
    """The values the page CHECK allows today (whatever migrations ran before)."""
    definition = (
        op.get_bind()
        .execute(
            sa.text(
                "SELECT pg_get_constraintdef(oid) FROM pg_constraint "
                "WHERE conname = :name AND conrelid = CAST(:table AS regclass)"
            ),
            {"name": _name(table), "table": table},
        )
        .scalar_one()
    )
    return tuple(dict.fromkeys(re.findall(r"'([^']+)'", str(definition))))


def _set(table: str, values: Sequence[str]) -> None:
    allowed = ", ".join(f"'{v}'" for v in values)
    op.execute(f"ALTER TABLE {table} DROP CONSTRAINT IF EXISTS {_name(table)}")
    op.execute(f"ALTER TABLE {table} ADD CONSTRAINT {_name(table)} CHECK (page IN ({allowed}))")


def upgrade() -> None:
    for table in TABLES:
        live = _live_values(table)
        _set(table, (*live, *(p for p in NEW_PAGES if p not in live)))


def downgrade() -> None:
    quoted = ", ".join(f"'{p}'" for p in NEW_PAGES)
    for table in TABLES:
        op.execute(f"ALTER TABLE {table} NO FORCE ROW LEVEL SECURITY")
        op.execute(f"DELETE FROM {table} WHERE page IN ({quoted})")
        op.execute(f"ALTER TABLE {table} FORCE ROW LEVEL SECURITY")
        _set(table, tuple(v for v in _live_values(table) if v not in NEW_PAGES))
