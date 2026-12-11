"""inland_trips: the trip's destination address (postal code, region, distance)

Revision ID: 0771
Revises: 0876
Create Date: 2026-12-12

Ticket #639 (ADR 0350 trips, ADR 0396 government files). Written by hand.

Three nullable, pack-neutral columns on `inland_trips`, typed by the person: `to_postal_code`
varchar(16), `to_region` varchar(6) (an ISO 3166-2 subdivision code; CHECK `to_region_format`
`^[A-Z]{2}-[A-Z0-9]{1,3}$`, e.g. `IN-GJ`) and `distance_km` integer (CHECK
`distance_km_non_negative`, `>= 0`). The IN pack's e-way bill file needs the port of exit's PIN
and state, which no other record holds. The table already has row-level security; this adds
columns only, so existing trips read NULL. The downgrade drops the CHECKs and the columns.
"""

from __future__ import annotations

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

revision: str = "0771"
down_revision: str | None = "0876"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None

TABLE = "inland_trips"


def upgrade() -> None:
    op.add_column(TABLE, sa.Column("to_postal_code", sa.String(16), nullable=True))
    op.add_column(TABLE, sa.Column("to_region", sa.String(6), nullable=True))
    op.add_column(TABLE, sa.Column("distance_km", sa.Integer(), nullable=True))
    op.create_check_constraint(
        op.f(f"ck_{TABLE}_to_region_format"),
        TABLE,
        "to_region IS NULL OR to_region ~ '^[A-Z]{2}-[A-Z0-9]{1,3}$'",
    )
    op.create_check_constraint(
        op.f(f"ck_{TABLE}_distance_km_non_negative"),
        TABLE,
        "distance_km IS NULL OR distance_km >= 0",
    )


def downgrade() -> None:
    op.drop_constraint(op.f(f"ck_{TABLE}_distance_km_non_negative"), TABLE, type_="check")
    op.drop_constraint(op.f(f"ck_{TABLE}_to_region_format"), TABLE, type_="check")
    for column in ("distance_km", "to_region", "to_postal_code"):
        op.drop_column(TABLE, column)
