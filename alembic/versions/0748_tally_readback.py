"""tally read-back: GUIDs on masters and links, stock item links, master reviews

Revision ID: 0748
Revises: 0611
Create Date: 2026-12-10

Ticket #675, ADR 0733.

- `tally_masters.guid` and `tally_party_ledgers.tally_guid` (nullable): Tally's own id of a master,
  so a rename can be told from a new ledger (older bridges send none).
- New tenant table `tally_stock_item_links` (forced RLS): the stock item a product is matched to.
- New tenant table `tally_master_reviews` (forced RLS): names a person decides on (ambiguous
  matches, linked names that vanished from Tally).

Downgrade drops both tables and the two columns.
"""

from __future__ import annotations

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects import postgresql

from app.db.rls import tenant_rls_sql

revision: str = "0748"
down_revision: str | None = "0611"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None

LINKS = "tally_stock_item_links"
REVIEWS = "tally_master_reviews"


def _common() -> list[sa.Column[object]]:
    return [
        sa.Column("id", sa.Uuid(), nullable=False),
        sa.Column("tenant_id", sa.Uuid(), nullable=False),
        sa.Column(
            "created_at",
            sa.DateTime(timezone=True),
            server_default=sa.text("now()"),
            nullable=False,
        ),
        sa.Column(
            "updated_at",
            sa.DateTime(timezone=True),
            server_default=sa.text("now()"),
            nullable=False,
        ),
        sa.Column("created_by", sa.Uuid(), nullable=True),
        sa.Column("updated_by", sa.Uuid(), nullable=True),
    ]


def upgrade() -> None:
    op.add_column("tally_masters", sa.Column("guid", sa.String(length=64), nullable=True))
    op.add_column(
        "tally_party_ledgers", sa.Column("tally_guid", sa.String(length=64), nullable=True)
    )

    op.create_table(
        LINKS,
        sa.Column("product_id", sa.Uuid(), nullable=False),
        sa.Column("stock_item_name", sa.String(length=200), nullable=False),
        sa.Column("tally_guid", sa.String(length=64), nullable=True),
        sa.Column("matched_by", sa.String(length=16), nullable=False),
        *_common(),
        sa.CheckConstraint(
            "matched_by IN ('auto', 'person')",
            name=op.f("ck_tally_stock_item_links_matched_by_valid"),
        ),
        sa.ForeignKeyConstraint(
            ["product_id"],
            ["products.id"],
            name=op.f("fk_tally_stock_item_links_product_id_products"),
            ondelete="CASCADE",
        ),
        sa.PrimaryKeyConstraint("id", name=op.f("pk_tally_stock_item_links")),
    )
    op.create_index(op.f("ix_tally_stock_item_links_tenant_id"), LINKS, ["tenant_id"])
    op.create_index(
        "uq_tally_stock_item_links_product", LINKS, ["tenant_id", "product_id"], unique=True
    )

    op.create_table(
        REVIEWS,
        sa.Column("kind", sa.String(length=16), nullable=False),
        sa.Column("reason", sa.String(length=16), nullable=False),
        sa.Column("tally_name", sa.String(length=200), nullable=False),
        sa.Column("tally_parent", sa.String(length=200), nullable=True),
        sa.Column("tally_guid", sa.String(length=64), nullable=True),
        sa.Column("candidates", postgresql.JSONB(astext_type=sa.Text()), nullable=False),
        sa.Column("party_id", sa.Uuid(), nullable=True),
        sa.Column("product_id", sa.Uuid(), nullable=True),
        sa.Column("status", sa.String(length=16), nullable=False),
        sa.Column("resolved_by", sa.Uuid(), nullable=True),
        sa.Column("resolved_at", sa.DateTime(timezone=True), nullable=True),
        *_common(),
        sa.CheckConstraint(
            "kind IN ('ledger', 'stock_item')", name=op.f("ck_tally_master_reviews_kind_valid")
        ),
        sa.CheckConstraint(
            "reason IN ('ambiguous', 'missing')", name=op.f("ck_tally_master_reviews_reason_valid")
        ),
        sa.CheckConstraint(
            "status IN ('open', 'linked', 'ignored')",
            name=op.f("ck_tally_master_reviews_status_valid"),
        ),
        sa.CheckConstraint(
            "(status = 'open') = (resolved_at IS NULL)",
            name=op.f("ck_tally_master_reviews_resolved_when_closed"),
        ),
        sa.ForeignKeyConstraint(
            ["party_id"],
            ["parties.id"],
            name=op.f("fk_tally_master_reviews_party_id_parties"),
            ondelete="RESTRICT",
        ),
        sa.ForeignKeyConstraint(
            ["product_id"],
            ["products.id"],
            name=op.f("fk_tally_master_reviews_product_id_products"),
            ondelete="CASCADE",
        ),
        sa.PrimaryKeyConstraint("id", name=op.f("pk_tally_master_reviews")),
    )
    op.create_index(op.f("ix_tally_master_reviews_tenant_id"), REVIEWS, ["tenant_id"])
    op.create_index(
        "uq_tally_master_reviews_open",
        REVIEWS,
        ["tenant_id", "kind", "reason", "tally_name"],
        unique=True,
        postgresql_where=sa.text("status = 'open'"),
    )
    op.create_index(
        "ix_tally_master_reviews_list", REVIEWS, ["tenant_id", "status", "created_at", "id"]
    )
    for table in (LINKS, REVIEWS):
        for statement in tenant_rls_sql(table):
            op.execute(statement)


def downgrade() -> None:
    op.drop_index("ix_tally_master_reviews_list", table_name=REVIEWS)
    op.drop_index("uq_tally_master_reviews_open", table_name=REVIEWS)
    op.drop_index(op.f("ix_tally_master_reviews_tenant_id"), table_name=REVIEWS)
    op.drop_table(REVIEWS)
    op.drop_index("uq_tally_stock_item_links_product", table_name=LINKS)
    op.drop_index(op.f("ix_tally_stock_item_links_tenant_id"), table_name=LINKS)
    op.drop_table(LINKS)
    op.drop_column("tally_party_ledgers", "tally_guid")
    op.drop_column("tally_masters", "guid")
