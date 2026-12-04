"""inland trips: the truck or rail legs of a shipment and the containers they carry

Revision ID: 0430
Revises: 0468
Create Date: 2026-12-04

Written by hand (ADR 0350). New tenant tables with forced RLS: `inland_trips` and
`inland_trip_containers`. The CHECKs mirror `TripLeg` and `TripStatus`.
"""

from __future__ import annotations

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

from app.db.rls import tenant_rls_sql

revision: str = "0430"
down_revision: str | None = "0468"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None

NEW_TABLES = ("inland_trips", "inland_trip_containers")
LEGS = ("pre_carriage", "on_carriage")
STATUSES = ("planned", "dispatched", "in_transit", "delivered", "cancelled")


def _listed(values: Sequence[str]) -> str:
    return ", ".join(f"'{v}'" for v in values)


def upgrade() -> None:
    op.create_table(
        "inland_trips",
        sa.Column("shipment_id", sa.Uuid(), nullable=False),
        sa.Column("leg", sa.String(length=16), nullable=False),
        sa.Column("transporter_party_id", sa.Uuid(), nullable=True),
        sa.Column("transporter_name", sa.String(length=200), nullable=True),
        sa.Column("vehicle_number", sa.String(length=30), nullable=True),
        sa.Column("driver_name", sa.String(length=120), nullable=True),
        sa.Column("driver_phone", sa.String(length=32), nullable=True),
        sa.Column("consignment_note_no", sa.String(length=60), nullable=True),
        sa.Column("transport_permit_no", sa.String(length=60), nullable=True),
        sa.Column("transport_permit_valid_until", sa.DateTime(timezone=True), nullable=True),
        sa.Column("from_place", sa.String(length=200), nullable=False),
        sa.Column("to_place", sa.String(length=200), nullable=False),
        sa.Column("planned_departure_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("departed_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("arrived_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column(
            "status", sa.String(length=16), server_default=sa.text("'planned'"), nullable=False
        ),
        sa.Column("notes", sa.Text(), nullable=True),
        sa.Column("version", sa.Integer(), nullable=False),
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
        sa.CheckConstraint(f"leg IN ({_listed(LEGS)})", name=op.f("ck_inland_trips_leg_valid")),
        sa.CheckConstraint(
            f"status IN ({_listed(STATUSES)})", name=op.f("ck_inland_trips_status_valid")
        ),
        sa.CheckConstraint(
            "transporter_party_id IS NOT NULL OR transporter_name IS NOT NULL",
            name=op.f("ck_inland_trips_has_transporter"),
        ),
        sa.ForeignKeyConstraint(
            ["shipment_id"], ["shipments.id"], name=op.f("fk_inland_trips_shipment_id_shipments")
        ),
        sa.ForeignKeyConstraint(
            ["transporter_party_id"],
            ["parties.id"],
            name=op.f("fk_inland_trips_transporter_party_id_parties"),
        ),
        sa.PrimaryKeyConstraint("id", name=op.f("pk_inland_trips")),
    )
    op.create_index(op.f("ix_inland_trips_tenant_id"), "inland_trips", ["tenant_id"])
    op.create_index(op.f("ix_inland_trips_shipment_id"), "inland_trips", ["shipment_id"])

    op.create_table(
        "inland_trip_containers",
        sa.Column("trip_id", sa.Uuid(), nullable=False),
        sa.Column("container_id", sa.Uuid(), nullable=False),
        sa.Column("tenant_id", sa.Uuid(), nullable=False),
        sa.ForeignKeyConstraint(
            ["trip_id"],
            ["inland_trips.id"],
            name=op.f("fk_inland_trip_containers_trip_id_inland_trips"),
            ondelete="CASCADE",
        ),
        sa.ForeignKeyConstraint(
            ["container_id"],
            ["containers.id"],
            name=op.f("fk_inland_trip_containers_container_id_containers"),
        ),
        sa.PrimaryKeyConstraint("trip_id", "container_id", name=op.f("pk_inland_trip_containers")),
    )
    op.create_index(
        op.f("ix_inland_trip_containers_tenant_id"), "inland_trip_containers", ["tenant_id"]
    )
    op.create_index(
        op.f("ix_inland_trip_containers_container_id"), "inland_trip_containers", ["container_id"]
    )

    for table in NEW_TABLES:
        for stmt in tenant_rls_sql(table):
            op.execute(stmt)


def downgrade() -> None:
    # FORCE ROW LEVEL SECURITY hides rows from the owner too; dropping the tables needs no rows
    # visible, so nothing is lifted here.
    op.drop_table("inland_trip_containers")
    op.drop_table("inland_trips")
