"""status tracks: the shipment's single stage becomes four parallel tracks plus a status

Revision ID: 0040
Revises: 0031
Create Date: 2026-12-01

Written by hand (ADR 0071-0073, amending ADR 0002 and 0020).

- `shipments` gains `status` (open / on_hold / closed / cancelled), `ops_state`,
  `documents_state`, `money_state`, `regulatory_state` (each with a `*_since` time), the computed
  board `phase` and `realisation_required` (the tenant's pack realises this direction, ADR 0045).
  `stage`, `previous_stage` and `stage_changed_at` are dropped.
- `shipment_track_changes` (tenant RLS): who moved which track, when and why.
- Saved views and view preferences of the shipments page: `group_by = stage` becomes `phase`,
  a `stage` filter becomes a `phase` filter.

Every existing stage maps to the four tracks (the stage a shipment on hold left is used); money is
read from the shipment's invoices and realisation records, an import's clearance from its
`IMPORT_CLEARED` milestone, `booked` needs a confirmed current booking. The coordinator moves
tracks further forward from the facts on the next proposal; it never moves them back.

| stage | ops | documents | regulatory |
|---|---|---|---|
| planning | planning | not_started | not_started |
| booking | booked if the current booking is confirmed, else planning | not_started | not_started |
| docs | booked | in_progress | not_started |
| customs | booked | in_progress | filed |
| at_sea | sailed | in_progress | cleared (import: filed unless IMPORT_CLEARED) |
| arrived | arrived | in_progress | as at_sea |
| payment | arrived | released | as at_sea |
| closed | delivered | released | complete |
| cancelled | as booking | not_started | not_started |

The downgrade maps back (`app.core.shipment_status.legacy_stage`, plus: a planning shipment with a
current booking was in `booking`). RLS is FORCEd on tenant tables, which hides rows from the owner
too, so the backfills run with FORCE switched off inside this migration's transaction.
"""

from __future__ import annotations

import json
from collections.abc import Sequence
from typing import Any

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects import postgresql

from app.db.rls import tenant_rls_sql

revision: str = "0040"
down_revision: str | None = "0031"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None

UNFORCED = (
    "shipments",
    "bookings",
    "milestones",
    "invoices",
    "realisation_records",
    "view_preferences",
    "saved_views",
)

STATUSES = ("open", "on_hold", "closed", "cancelled")
OPS = ("planning", "booked", "cargo_ready", "gated_in", "sailed", "arrived", "delivered")
DOCUMENTS = ("not_started", "in_progress", "approved", "released")
MONEY = ("not_invoiced", "invoiced", "partly_paid", "paid", "realised")
REGULATORY = ("not_started", "filed", "cleared", "post_shipment", "complete", "not_applicable")
PHASES = (
    "planning",
    "pre_shipment",
    "in_transit",
    "post_shipment",
    "ready_to_close",
    "on_hold",
    "closed",
    "cancelled",
)
STAGES = (
    "planning",
    "booking",
    "docs",
    "customs",
    "at_sea",
    "arrived",
    "payment",
    "closed",
    "on_hold",
    "cancelled",
)
TRACKS = ("ops", "documents", "money", "regulatory", "shipment")
SOURCES = ("manual", "derived")
ACTOR_TYPES = ("human", "ai", "system")

# Saved views of the shipments page: a stage filter becomes a phase filter, and back.
STAGE_TO_PHASE = {
    "planning": "planning",
    "booking": "pre_shipment",
    "docs": "pre_shipment",
    "customs": "pre_shipment",
    "at_sea": "in_transit",
    "arrived": "post_shipment",
    "payment": "post_shipment",
    "closed": "closed",
    "on_hold": "on_hold",
    "cancelled": "cancelled",
}
PHASE_TO_STAGE = {
    "planning": "planning",
    "pre_shipment": "docs",
    "in_transit": "at_sea",
    "post_shipment": "arrived",
    "ready_to_close": "payment",
    "on_hold": "on_hold",
    "closed": "closed",
    "cancelled": "cancelled",
}
TRACK_GROUPS = ("phase", "ops", "documents", "money", "regulatory")


def _in(values: Sequence[str]) -> str:
    return ", ".join(f"'{v}'" for v in values)


def _check(table: str, name: str, expr: str) -> None:
    op.create_check_constraint(op.f(f"ck_{table}_{name}"), table, expr)


def _drop_check(table: str, name: str) -> None:
    op.drop_constraint(op.f(f"ck_{table}_{name}"), table, type_="check")


# ---------------------------------------------------------------- upgrade SQL

EFFECTIVE = "CASE WHEN s.stage = 'on_hold' THEN s.previous_stage ELSE s.stage END"
CONFIRMED = (
    "EXISTS (SELECT 1 FROM bookings b WHERE b.shipment_id = s.id AND b.is_current"
    " AND b.status = 'confirmed')"
)
IMPORT_CLEARED = (
    "EXISTS (SELECT 1 FROM milestones m WHERE m.shipment_id = s.id"
    " AND m.code = 'IMPORT_CLEARED' AND m.actual_at IS NOT NULL)"
)
CLEARED = (
    f"CASE WHEN s.trade_direction = 'export' OR {IMPORT_CLEARED} THEN 'cleared' ELSE 'filed' END"
)

BACKFILL_TRACKS = f"""
UPDATE shipments s SET
  status = CASE WHEN s.stage IN ('on_hold', 'closed', 'cancelled') THEN s.stage ELSE 'open' END,
  ops_state = CASE {EFFECTIVE}
    WHEN 'planning' THEN 'planning'
    WHEN 'docs' THEN 'booked'
    WHEN 'customs' THEN 'booked'
    WHEN 'at_sea' THEN 'sailed'
    WHEN 'arrived' THEN 'arrived'
    WHEN 'payment' THEN 'arrived'
    WHEN 'closed' THEN 'delivered'
    ELSE CASE WHEN {CONFIRMED} THEN 'booked' ELSE 'planning' END
  END,
  documents_state = CASE {EFFECTIVE}
    WHEN 'docs' THEN 'in_progress'
    WHEN 'customs' THEN 'in_progress'
    WHEN 'at_sea' THEN 'in_progress'
    WHEN 'arrived' THEN 'in_progress'
    WHEN 'payment' THEN 'released'
    WHEN 'closed' THEN 'released'
    ELSE 'not_started'
  END,
  regulatory_state = CASE {EFFECTIVE}
    WHEN 'customs' THEN 'filed'
    WHEN 'at_sea' THEN {CLEARED}
    WHEN 'arrived' THEN {CLEARED}
    WHEN 'payment' THEN {CLEARED}
    WHEN 'closed' THEN 'complete'
    ELSE 'not_started'
  END,
  status_since = COALESCE(s.stage_changed_at, s.created_at),
  ops_since = COALESCE(s.stage_changed_at, s.created_at),
  documents_since = COALESCE(s.stage_changed_at, s.created_at),
  money_since = COALESCE(s.stage_changed_at, s.created_at),
  regulatory_since = COALESCE(s.stage_changed_at, s.created_at)
"""

BACKFILL_MONEY = """
UPDATE shipments s SET money_state = CASE
    WHEN COALESCE(i.total, 0) = 0 THEN 'not_invoiced'
    WHEN i.paid = i.total THEN CASE
      WHEN s.realisation_required AND COALESCE(r.total, 0) > 0 AND r.complete = r.total
        THEN 'realised'
      ELSE 'paid' END
    WHEN i.with_payment > 0 THEN 'partly_paid'
    ELSE 'invoiced'
  END
FROM shipments x
LEFT JOIN (
  SELECT shipment_id, count(*) AS total,
         count(*) FILTER (WHERE status = 'paid') AS paid,
         count(*) FILTER (WHERE settled_amount > 0) AS with_payment
  FROM invoices WHERE status <> 'cancelled' AND shipment_id IS NOT NULL GROUP BY shipment_id
) i ON i.shipment_id = x.id
LEFT JOIN (
  SELECT shipment_id, count(*) AS total, count(*) FILTER (WHERE status = 'complete') AS complete
  FROM realisation_records WHERE shipment_id IS NOT NULL GROUP BY shipment_id
) r ON r.shipment_id = x.id
WHERE x.id = s.id
"""

# Same as app.core.shipment_status.phase_of.
ALL_COMPLETE = (
    "s.ops_state = 'delivered' AND s.documents_state = 'released'"
    " AND (s.money_state = 'realised' OR (s.money_state = 'paid' AND NOT s.realisation_required))"
    " AND s.regulatory_state IN ('complete', 'not_applicable')"
)
BACKFILL_PHASE = f"""
UPDATE shipments s SET phase = CASE
    WHEN s.status IN ('cancelled', 'closed', 'on_hold') THEN s.status
    WHEN {ALL_COMPLETE} THEN 'ready_to_close'
    WHEN s.ops_state = 'planning' THEN 'planning'
    WHEN s.ops_state IN ('booked', 'cargo_ready', 'gated_in') THEN 'pre_shipment'
    WHEN s.ops_state = 'sailed' THEN 'in_transit'
    ELSE 'post_shipment'
  END
"""

# ---------------------------------------------------------------- downgrade SQL

HAS_BOOKING = "EXISTS (SELECT 1 FROM bookings b WHERE b.shipment_id = s.id AND b.is_current)"
# Same as app.core.shipment_status.checkpoint, plus the booking a planning shipment may have.
BASE_STAGE = f"""CASE
    WHEN s.ops_state IN ('arrived', 'delivered') THEN
      CASE WHEN s.documents_state = 'released' THEN 'payment' ELSE 'arrived' END
    WHEN s.ops_state = 'sailed' THEN 'at_sea'
    WHEN s.regulatory_state IN ('filed', 'cleared', 'post_shipment', 'complete') THEN 'customs'
    WHEN s.ops_state IN ('booked', 'cargo_ready', 'gated_in') THEN
      CASE WHEN s.documents_state = 'not_started' THEN 'booking' ELSE 'docs' END
    WHEN {HAS_BOOKING} THEN 'booking'
    ELSE 'planning'
  END"""
BACKFILL_STAGE = f"""
UPDATE shipments s SET
  stage = CASE WHEN s.status = 'open' THEN {BASE_STAGE} ELSE s.status END,
  previous_stage = CASE WHEN s.status = 'on_hold' THEN {BASE_STAGE} END,
  stage_changed_at = GREATEST(
    s.status_since, s.ops_since, s.documents_since, s.money_since, s.regulatory_since
  )
"""


def _realisation_directions() -> dict[str, tuple[str, ...]]:
    """Countries whose pack realises proceeds, and for which trade directions (ADR 0045). Packs
    are pure data and code; read them as of this revision."""
    from app.packs.registry import get_pack

    bind = op.get_bind()
    out: dict[str, tuple[str, ...]] = {}
    for (country,) in bind.execute(sa.text("SELECT DISTINCT country FROM tenants")).all():
        scheme = get_pack(country).realisation
        if scheme is not None:
            out[country] = tuple(d.value for d in scheme.directions)
    return out


def _remap_views(*, upgrade: bool) -> None:
    bind = op.get_bind()
    for table in ("view_preferences", "saved_views"):
        rows = bind.execute(
            sa.text(f"SELECT id, group_by, filters FROM {table} WHERE page = 'shipments'")
        ).all()
        for row_id, group_by, filters in rows:
            new_group, new_filters = _remap(group_by, dict(filters or {}), upgrade=upgrade)
            if new_group == group_by and new_filters == (filters or {}):
                continue
            bind.execute(
                sa.text(
                    f"UPDATE {table} SET group_by = :g, filters = CAST(:f AS jsonb) WHERE id = :id"
                ),
                {"g": new_group, "f": json.dumps(new_filters), "id": row_id},
            )


def _remap(
    group_by: str | None, filters: dict[str, Any], *, upgrade: bool
) -> tuple[str | None, dict[str, Any]]:
    old_key, new_key = ("stage", "phase") if upgrade else ("phase", "stage")
    mapping = STAGE_TO_PHASE if upgrade else PHASE_TO_STAGE
    if upgrade and group_by == "stage":
        group_by = "phase"
    elif not upgrade and group_by in TRACK_GROUPS:
        group_by = "stage"
    if not upgrade:
        for key in ("ops", "documents", "money", "regulatory"):
            filters.pop(key, None)
    if old_key in filters:
        raw = filters.pop(old_key)
        values = raw if isinstance(raw, list) else [raw]
        mapped: list[str] = []
        for value in values:
            target = mapping.get(str(value))
            if target is not None and target not in mapped:
                mapped.append(target)
        if mapped:
            filters[new_key] = mapped
    return group_by, filters


def upgrade() -> None:
    for table in UNFORCED:
        op.execute(f"ALTER TABLE {table} NO FORCE ROW LEVEL SECURITY")

    now = sa.text("now()")
    for column in ("status", "ops_state", "documents_state", "money_state", "regulatory_state"):
        op.add_column("shipments", sa.Column(column, sa.String(length=16), nullable=True))
    for column in ("status", "ops", "documents", "money", "regulatory"):
        op.add_column(
            "shipments",
            sa.Column(
                f"{column}_since", sa.DateTime(timezone=True), server_default=now, nullable=False
            ),
        )
    op.add_column("shipments", sa.Column("phase", sa.String(length=16), nullable=True))
    op.add_column(
        "shipments",
        sa.Column(
            "realisation_required", sa.Boolean(), server_default=sa.text("false"), nullable=False
        ),
    )

    op.execute(BACKFILL_TRACKS)
    for country, directions in _realisation_directions().items():
        op.get_bind().execute(
            sa.text(
                "UPDATE shipments s SET realisation_required = true FROM tenants t"
                " WHERE t.id = s.tenant_id AND t.country = :country"
                " AND s.trade_direction = ANY(:directions)"
            ),
            {"country": country, "directions": list(directions)},
        )
    op.execute(BACKFILL_MONEY)
    op.execute(BACKFILL_PHASE)

    for column in ("status", "ops_state", "documents_state", "money_state", "regulatory_state"):
        op.alter_column("shipments", column, nullable=False)
    op.alter_column("shipments", "phase", nullable=False)

    _drop_check("shipments", "hold_has_reason")
    _drop_check("shipments", "cancel_reason")
    _drop_check("shipments", "stage_valid")
    _drop_check("shipments", "previous_stage_valid")
    op.drop_index("ix_shipments_tenant_stage", table_name="shipments")
    op.drop_column("shipments", "stage")
    op.drop_column("shipments", "previous_stage")
    op.drop_column("shipments", "stage_changed_at")

    _check("shipments", "status_valid", f"status IN ({_in(STATUSES)})")
    _check("shipments", "ops_state_valid", f"ops_state IN ({_in(OPS)})")
    _check("shipments", "documents_state_valid", f"documents_state IN ({_in(DOCUMENTS)})")
    _check("shipments", "money_state_valid", f"money_state IN ({_in(MONEY)})")
    _check("shipments", "regulatory_state_valid", f"regulatory_state IN ({_in(REGULATORY)})")
    _check("shipments", "phase_valid", f"phase IN ({_in(PHASES)})")
    _check("shipments", "hold_has_reason", "status <> 'on_hold' OR hold_reason IS NOT NULL")
    _check("shipments", "cancel_reason", "status <> 'cancelled' OR cancel_reason IS NOT NULL")
    op.create_index("ix_shipments_tenant_phase", "shipments", ["tenant_id", "phase"], unique=False)

    _remap_views(upgrade=True)

    op.create_table(
        "shipment_track_changes",
        sa.Column("id", sa.Uuid(), nullable=False),
        sa.Column("tenant_id", sa.Uuid(), nullable=False),
        sa.Column("shipment_id", sa.Uuid(), nullable=False),
        sa.Column("track", sa.String(length=16), nullable=False),
        sa.Column("from_state", sa.String(length=16), nullable=False),
        sa.Column("to_state", sa.String(length=16), nullable=False),
        sa.Column("source", sa.String(length=16), nullable=False),
        sa.Column("reason", sa.Text(), nullable=True),
        sa.Column("evidence", postgresql.JSONB(astext_type=sa.Text()), nullable=False),
        sa.Column("proposal", sa.String(length=40), nullable=False),
        sa.Column("actor_type", sa.String(length=16), nullable=False),
        sa.Column("actor_id", sa.Uuid(), nullable=True),
        sa.Column("at", sa.DateTime(timezone=True), nullable=False),
        sa.CheckConstraint(
            f"track IN ({_in(TRACKS)})", name=op.f("ck_shipment_track_changes_track_valid")
        ),
        sa.CheckConstraint(
            f"source IN ({_in(SOURCES)})", name=op.f("ck_shipment_track_changes_source_valid")
        ),
        sa.CheckConstraint(
            f"actor_type IN ({_in(ACTOR_TYPES)})",
            name=op.f("ck_shipment_track_changes_actor_type_valid"),
        ),
        sa.CheckConstraint("from_state <> to_state", name=op.f("ck_shipment_track_changes_moves")),
        sa.ForeignKeyConstraint(
            ["shipment_id"],
            ["shipments.id"],
            name=op.f("fk_shipment_track_changes_shipment_id_shipments"),
            ondelete="CASCADE",
        ),
        sa.ForeignKeyConstraint(
            ["actor_id"],
            ["users.id"],
            name=op.f("fk_shipment_track_changes_actor_id_users"),
            ondelete="SET NULL",
        ),
        sa.PrimaryKeyConstraint("id", name=op.f("pk_shipment_track_changes")),
    )
    op.create_index(
        op.f("ix_shipment_track_changes_tenant_id"),
        "shipment_track_changes",
        ["tenant_id"],
        unique=False,
    )
    op.create_index(
        "ix_shipment_track_changes_shipment",
        "shipment_track_changes",
        ["shipment_id", "at", "id"],
        unique=False,
    )
    for statement in tenant_rls_sql("shipment_track_changes"):
        op.execute(statement)

    for table in UNFORCED:
        op.execute(f"ALTER TABLE {table} FORCE ROW LEVEL SECURITY")


def downgrade() -> None:
    for table in UNFORCED:
        op.execute(f"ALTER TABLE {table} NO FORCE ROW LEVEL SECURITY")

    op.drop_table("shipment_track_changes")
    _remap_views(upgrade=False)

    op.add_column("shipments", sa.Column("stage", sa.String(length=16), nullable=True))
    op.add_column("shipments", sa.Column("previous_stage", sa.String(length=16), nullable=True))
    op.add_column(
        "shipments", sa.Column("stage_changed_at", sa.DateTime(timezone=True), nullable=True)
    )
    op.execute(BACKFILL_STAGE)
    op.alter_column("shipments", "stage", nullable=False)

    op.drop_index("ix_shipments_tenant_phase", table_name="shipments")
    for name in (
        "status_valid",
        "ops_state_valid",
        "documents_state_valid",
        "money_state_valid",
        "regulatory_state_valid",
        "phase_valid",
        "hold_has_reason",
        "cancel_reason",
    ):
        _drop_check("shipments", name)
    for column in (
        "status",
        "status_since",
        "ops_state",
        "ops_since",
        "documents_state",
        "documents_since",
        "money_state",
        "money_since",
        "regulatory_state",
        "regulatory_since",
        "phase",
        "realisation_required",
    ):
        op.drop_column("shipments", column)

    _check("shipments", "stage_valid", f"stage IN ({_in(STAGES)})")
    _check(
        "shipments",
        "previous_stage_valid",
        f"previous_stage IS NULL OR previous_stage IN ({_in(STAGES)})",
    )
    _check(
        "shipments",
        "hold_has_reason",
        "stage <> 'on_hold' OR (previous_stage IS NOT NULL AND hold_reason IS NOT NULL)",
    )
    _check("shipments", "cancel_reason", "stage <> 'cancelled' OR cancel_reason IS NOT NULL")
    op.create_index("ix_shipments_tenant_stage", "shipments", ["tenant_id", "stage"], unique=False)

    for table in UNFORCED:
        op.execute(f"ALTER TABLE {table} FORCE ROW LEVEL SECURITY")
