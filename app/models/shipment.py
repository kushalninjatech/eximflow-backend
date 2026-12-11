"""The shipment (the deal file) and what hangs off it: cargo lines, carrier bookings with their
cut-offs, containers and their contents, milestones (schema_v0 §6, §7, §14) and the history of its
status tracks (ADR 0071).

Every write to these tables goes through `ShipmentCoordinator` (ADR 0002): it locks the shipment
row, applies one proposal and bumps `shipments.version`.
"""

from __future__ import annotations

import uuid
from datetime import datetime
from decimal import Decimal
from typing import Any

from sqlalchemy import CheckConstraint, ForeignKey, Index, Numeric, String, Text, func, text
from sqlalchemy.dialects.postgresql import ARRAY, JSONB
from sqlalchemy.orm import Mapped, mapped_column

from app.core.constants import ActorType, TradeDirection, TradeFlow
from app.core.execution_constants import FreightTerms, InsuranceResponsibility
from app.core.shipment_constants import (
    BookingStatus,
    DocumentsState,
    IncotermCode,
    MilestoneCode,
    MilestoneSource,
    MoneyState,
    OpsState,
    PackingMaterial,
    PaymentMethod,
    RegulatoryState,
    RiskLevel,
    ShipmentPhase,
    ShipmentStatus,
    Track,
    TrackChangeSource,
    TransportMode,
    VgmMethod,
)
from app.db.base import (
    ArchiveMixin,
    AuditMixin,
    Base,
    TenantMixin,
    TimestampMixin,
    UUIDPrimaryKeyMixin,
    VersionMixin,
    enum_check,
)
from app.db.entities import EntityScopedMixin

UNLOCODE_CHECK = "~ '^[A-Z]{2}[A-Z2-9]{3}$'"


def _unlocode(column: str) -> CheckConstraint:
    return CheckConstraint(
        f"{column} IS NULL OR {column} {UNLOCODE_CHECK}", name=f"{column}_format"
    )


def _money_pair(amount: str, currency: str, name: str) -> CheckConstraint:
    return CheckConstraint(f"({amount} IS NULL) = ({currency} IS NULL)", name=name)


class Shipment(
    EntityScopedMixin,
    UUIDPrimaryKeyMixin,
    TenantMixin,
    TimestampMixin,
    AuditMixin,
    ArchiveMixin,
    VersionMixin,
    Base,
):
    __tablename__ = "shipments"
    __table_args__ = (
        enum_check("trade_direction", TradeDirection),
        enum_check("trade_flow", TradeFlow),  # --- #38 trade flow
        enum_check("mode", TransportMode),
        enum_check("incoterm", IncotermCode),
        enum_check("payment_method", PaymentMethod),
        enum_check("packing_material", PackingMaterial, nullable=True),
        enum_check("status", ShipmentStatus),
        enum_check("ops_state", OpsState),
        enum_check("documents_state", DocumentsState),
        enum_check("money_state", MoneyState),
        enum_check("regulatory_state", RegulatoryState),
        enum_check("phase", ShipmentPhase),
        enum_check("risk_level", RiskLevel),
        enum_check("freight_terms", FreightTerms, nullable=True),
        enum_check("insurance_responsibility", InsuranceResponsibility, nullable=True),
        _unlocode("pol"),
        _unlocode("pod"),
        _money_pair("value_amount", "value_currency", "value_has_currency"),
        CheckConstraint("status <> 'on_hold' OR hold_reason IS NOT NULL", name="hold_has_reason"),
        CheckConstraint("status <> 'cancelled' OR cancel_reason IS NOT NULL", name="cancel_reason"),
        CheckConstraint("open_blocking_discrepancies >= 0", name="discrepancies_not_negative"),
        CheckConstraint("tracking_delay_hours >= 0", name="tracking_delay_not_negative"),
        # Human references are unique among live shipments of a tenant.
        Index(
            "uq_shipments_tenant_ref_live",
            "tenant_id",
            "ref",
            unique=True,
            postgresql_where=text("archived_at IS NULL"),
        ),
        Index("ix_shipments_tenant_phase", "tenant_id", "phase"),
        Index("ix_shipments_tenant_customer", "tenant_id", "customer_id"),
        Index("ix_shipments_tenant_created", "tenant_id", "created_at", "id"),
    )

    ref: Mapped[str] = mapped_column(String(40))
    trade_direction: Mapped[str] = mapped_column(String(8), default=TradeDirection.EXPORT)
    # --- #38 trade flow (ADR 0301): direct, re-export, transshipment or merchant trade.
    trade_flow: Mapped[str] = mapped_column(
        String(16), default=TradeFlow.DIRECT, server_default=text("'direct'")
    )
    customer_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("parties.id"))
    # Us, or the supplier when drop-shipped. NULL means the tenant itself.
    shipper_id: Mapped[uuid.UUID | None] = mapped_column(ForeignKey("parties.id"), default=None)
    consignee_id: Mapped[uuid.UUID | None] = mapped_column(ForeignKey("parties.id"), default=None)
    # The exact consignee block, e.g. "TO THE ORDER OF <bank>" under an LC.
    consignee_text: Mapped[str | None] = mapped_column(Text, default=None)
    notify_party_id: Mapped[uuid.UUID | None] = mapped_column(
        ForeignKey("parties.id"), default=None
    )
    notify_text: Mapped[str | None] = mapped_column(Text, default=None)
    # The parties block (SHP-03b, ADR 0090): our appointed forwarder and customs broker (CHA), who
    # pays the main carriage and who insures it (defaults from the Incoterm at create).
    forwarder_id: Mapped[uuid.UUID | None] = mapped_column(ForeignKey("parties.id"), default=None)
    cha_id: Mapped[uuid.UUID | None] = mapped_column(ForeignKey("parties.id"), default=None)
    freight_terms: Mapped[str | None] = mapped_column(String(8), default=None)
    insurance_responsibility: Mapped[str | None] = mapped_column(String(8), default=None)
    mode: Mapped[str] = mapped_column(String(16), default=TransportMode.SEA)
    origin_country: Mapped[str | None] = mapped_column(String(2), default=None)
    destination_country: Mapped[str] = mapped_column(String(2))
    place_of_receipt: Mapped[str | None] = mapped_column(String(200), default=None)
    pol: Mapped[str | None] = mapped_column(String(5), default=None)
    pod: Mapped[str | None] = mapped_column(String(5), default=None)
    place_of_delivery: Mapped[str | None] = mapped_column(String(200), default=None)
    incoterm: Mapped[str] = mapped_column(String(3))
    incoterm_place: Mapped[str | None] = mapped_column(String(200), default=None)
    payment_method: Mapped[str] = mapped_column(String(16))
    payment_terms_days: Mapped[int | None] = mapped_column(default=None)
    sales_order_id: Mapped[uuid.UUID | None] = mapped_column(
        ForeignKey("sales_orders.id", ondelete="RESTRICT"), default=None, index=True
    )
    # letters_of_credit.shipment_id points back here: created after both tables (use_alter).
    lc_id: Mapped[uuid.UUID | None] = mapped_column(
        ForeignKey("letters_of_credit.id", ondelete="RESTRICT", use_alter=True), default=None
    )
    packing_material: Mapped[str | None] = mapped_column(String(16), default=None)
    is_fcl: Mapped[bool] = mapped_column(default=True)
    # Status tracks (ADR 0071): written only by the coordinator through the track machines.
    status: Mapped[str] = mapped_column(String(16), default=ShipmentStatus.OPEN)
    status_since: Mapped[datetime] = mapped_column(server_default=func.now())
    ops_state: Mapped[str] = mapped_column(String(16), default=OpsState.PLANNING)
    ops_since: Mapped[datetime] = mapped_column(server_default=func.now())
    documents_state: Mapped[str] = mapped_column(String(16), default=DocumentsState.NOT_STARTED)
    documents_since: Mapped[datetime] = mapped_column(server_default=func.now())
    money_state: Mapped[str] = mapped_column(String(16), default=MoneyState.NOT_INVOICED)
    money_since: Mapped[datetime] = mapped_column(server_default=func.now())
    regulatory_state: Mapped[str] = mapped_column(String(16), default=RegulatoryState.NOT_STARTED)
    regulatory_since: Mapped[datetime] = mapped_column(server_default=func.now())
    # Computed from the tracks after every applied proposal (board column, filters).
    phase: Mapped[str] = mapped_column(String(16), default=ShipmentPhase.PLANNING)
    # The tenant's country pack realises proceeds for this direction (money ends at `realised`).
    realisation_required: Mapped[bool] = mapped_column(default=False, server_default=text("false"))
    hold_reason: Mapped[str | None] = mapped_column(Text, default=None)
    cancel_reason: Mapped[str | None] = mapped_column(Text, default=None)
    owner_user_id: Mapped[uuid.UUID | None] = mapped_column(ForeignKey("users.id"), default=None)
    # Planned dates; overwritten from the current booking once there is one.
    etd: Mapped[datetime | None] = mapped_column(default=None)
    eta: Mapped[datetime | None] = mapped_column(default=None)
    # Cargo value: the sum of the lines, all in one currency.
    value_amount: Mapped[Decimal | None] = mapped_column(default=None)
    value_currency: Mapped[str | None] = mapped_column(String(3), default=None)
    # Computed by the coordinator, never typed by users (BUILD_PROMPT §4).
    risk_level: Mapped[str] = mapped_column(String(16), default=RiskLevel.ON_TRACK)
    risk_reasons: Mapped[list[dict[str, Any]]] = mapped_column(JSONB, default=list)
    risk_computed_at: Mapped[datetime | None] = mapped_column(default=None)
    # Signals other modules send as proposals (document check, payments).
    open_blocking_discrepancies: Mapped[int] = mapped_column(default=0)
    payment_overdue: Mapped[bool] = mapped_column(default=False)
    # Live tracking (ADR 0056): the first ETA tracking saw, and how far arrival has slipped since.
    baseline_eta: Mapped[datetime | None] = mapped_column(default=None)
    tracking_delay_hours: Mapped[int] = mapped_column(default=0, server_default=text("0"))
    notes: Mapped[str | None] = mapped_column(Text, default=None)
    # --- #294 returns: on a re-import shipment, the export it brings back (original shipment
    # ref, export declaration number and date, invoice number) and the pack's relief, if any
    # (ADR 0413). Written once, at creation, through `ShipmentCoordinator.create`.
    reimport_of: Mapped[dict[str, Any] | None] = mapped_column(JSONB, default=None)
    # --- end #294

    # --- #199 split merge (ADR 0351): lineage. The shipment this one was split from, and the
    # shipment this (cancelled) one was merged into.
    split_from_shipment_id: Mapped[uuid.UUID | None] = mapped_column(
        ForeignKey("shipments.id", ondelete="RESTRICT"), default=None, index=True
    )
    merged_into_shipment_id: Mapped[uuid.UUID | None] = mapped_column(
        ForeignKey("shipments.id", ondelete="RESTRICT"), default=None, index=True
    )
    # --- end #199


class ShipmentLine(UUIDPrimaryKeyMixin, TenantMixin, TimestampMixin, Base):
    """What goes in the shipment (supports partial shipments of an order line)."""

    __tablename__ = "shipment_lines"
    __table_args__ = (
        CheckConstraint("quantity > 0", name="quantity_positive"),
        CheckConstraint("packages_count IS NULL OR packages_count >= 0", name="packages_count"),
        CheckConstraint(
            "(net_weight IS NULL AND gross_weight IS NULL) OR weight_unit IS NOT NULL",
            name="weight_has_unit",
        ),
        CheckConstraint("volume IS NULL OR volume_unit IS NOT NULL", name="volume_has_unit"),
        _money_pair("value_amount", "value_currency", "value_has_currency"),
        Index("uq_shipment_lines_line_no", "shipment_id", "line_no", unique=True),
        # --- #640 line tax rate (ADR 0745)
        CheckConstraint(
            "tax_rate_pct IS NULL OR (tax_rate_pct >= 0 AND tax_rate_pct <= 100)",
            name="tax_rate_pct_range",
        ),
    )

    shipment_id: Mapped[uuid.UUID] = mapped_column(
        ForeignKey("shipments.id", ondelete="CASCADE"), index=True
    )
    line_no: Mapped[int]
    product_id: Mapped[uuid.UUID | None] = mapped_column(ForeignKey("products.id"), default=None)
    sales_order_line_id: Mapped[uuid.UUID | None] = mapped_column(
        ForeignKey("sales_order_lines.id", ondelete="SET NULL"), default=None
    )
    description: Mapped[str] = mapped_column(Text)
    hs_code: Mapped[str | None] = mapped_column(String(12), default=None)
    quantity: Mapped[Decimal]
    # UN/ECE Rec 20 (KGM, MTR, C62 ...)
    quantity_unit: Mapped[str] = mapped_column(String(8))
    packages_count: Mapped[int | None] = mapped_column(default=None)
    # UN/ECE Rec 21 (BG bags, DR drums, PX pallets, CT cartons ...)
    package_type: Mapped[str | None] = mapped_column(String(8), default=None)
    net_weight: Mapped[Decimal | None] = mapped_column(default=None)
    gross_weight: Mapped[Decimal | None] = mapped_column(default=None)
    weight_unit: Mapped[str | None] = mapped_column(String(8), default=None)
    volume: Mapped[Decimal | None] = mapped_column(default=None)
    volume_unit: Mapped[str | None] = mapped_column(String(8), default=None)
    value_amount: Mapped[Decimal | None] = mapped_column(default=None)
    value_currency: Mapped[str | None] = mapped_column(String(3), default=None)
    origin_country: Mapped[str | None] = mapped_column(String(2), default=None)
    marks_and_numbers: Mapped[str | None] = mapped_column(Text, default=None)
    # --- #640 line tax rate (ADR 0745): the seller-country indirect-tax rate for the goods, in
    # percent, whether or not tax is charged. NULL = not stated; 0 = zero-rated or exempt.
    tax_rate_pct: Mapped[Decimal | None] = mapped_column(Numeric(7, 4), default=None)


class Booking(UUIDPrimaryKeyMixin, TenantMixin, TimestampMixin, AuditMixin, Base):
    """A carrier booking (DCSA Booking 2.0). Re-bookings and rollovers keep history: only one is
    current per shipment."""

    __tablename__ = "bookings"
    __table_args__ = (
        enum_check("status", BookingStatus),
        CheckConstraint(
            "carrier_id IS NOT NULL OR forwarder_id IS NOT NULL", name="has_carrier_or_forwarder"
        ),
        CheckConstraint("etd IS NULL OR eta IS NULL OR eta >= etd", name="eta_after_etd"),
        CheckConstraint(
            "free_days_origin IS NULL OR free_days_origin >= 0", name="free_days_origin"
        ),
        CheckConstraint(
            "free_days_destination IS NULL OR free_days_destination >= 0",
            name="free_days_destination",
        ),
        Index(
            "uq_bookings_current",
            "shipment_id",
            unique=True,
            postgresql_where=text("is_current"),
        ),
        Index("ix_bookings_tenant_etd", "tenant_id", "etd"),
    )

    shipment_id: Mapped[uuid.UUID] = mapped_column(
        ForeignKey("shipments.id", ondelete="CASCADE"), index=True
    )
    carrier_id: Mapped[uuid.UUID | None] = mapped_column(ForeignKey("parties.id"), default=None)
    forwarder_id: Mapped[uuid.UUID | None] = mapped_column(ForeignKey("parties.id"), default=None)
    booking_request_ref: Mapped[str | None] = mapped_column(String(64), default=None)
    booking_number: Mapped[str | None] = mapped_column(String(64), default=None)
    service_contract_ref: Mapped[str | None] = mapped_column(String(64), default=None)
    status: Mapped[str] = mapped_column(String(20), default=BookingStatus.REQUESTED)
    vessel_name: Mapped[str | None] = mapped_column(String(120), default=None)
    vessel_imo: Mapped[str | None] = mapped_column(String(7), default=None)
    voyage_no: Mapped[str | None] = mapped_column(String(32), default=None)
    service_code: Mapped[str | None] = mapped_column(String(32), default=None)
    etd: Mapped[datetime | None] = mapped_column(default=None)
    eta: Mapped[datetime | None] = mapped_column(default=None)
    si_cutoff: Mapped[datetime | None] = mapped_column(default=None)
    vgm_cutoff: Mapped[datetime | None] = mapped_column(default=None)
    dg_cutoff: Mapped[datetime | None] = mapped_column(default=None)
    # Gate-in / FCL delivery cut-off.
    cy_cutoff: Mapped[datetime | None] = mapped_column(default=None)
    doc_cutoff: Mapped[datetime | None] = mapped_column(default=None)
    empty_pickup_depot: Mapped[str | None] = mapped_column(String(200), default=None)
    free_days_origin: Mapped[int | None] = mapped_column(default=None)
    free_days_destination: Mapped[int | None] = mapped_column(default=None)
    confirmed_at: Mapped[datetime | None] = mapped_column(default=None)
    is_current: Mapped[bool] = mapped_column(default=True)
    # Cancelled through `POST …/cancel` (ADR 0090): why and when. Roll-overs are in
    # `booking_rollovers`.
    cancel_reason: Mapped[str | None] = mapped_column(Text, default=None)
    cancelled_at: Mapped[datetime | None] = mapped_column(default=None)


class Container(UUIDPrimaryKeyMixin, TenantMixin, TimestampMixin, ArchiveMixin, Base):
    """A container of the shipment. Removing one archives it (ADR 0074, ADR 0090): refused while
    cargo, packing-list packages or a VGM declaration point at it."""

    __tablename__ = "containers"
    __table_args__ = (
        enum_check("vgm_method", VgmMethod, nullable=True),
        # ISO 6346 shape; the check digit is validated in the service.
        CheckConstraint(
            "container_number IS NULL OR container_number ~ '^[A-Z]{3}[UJZ][0-9]{7}$'",
            name="container_number_format",
        ),
        CheckConstraint(
            "size_type IS NULL OR size_type ~ '^[0-9A-Z]{4}$'", name="size_type_format"
        ),
        CheckConstraint(
            "(tare_weight IS NULL AND cargo_weight IS NULL AND vgm_weight IS NULL)"
            " OR weight_unit IS NOT NULL",
            name="weight_has_unit",
        ),
        # Unique among the shipment's live containers (an archived one frees its number).
        Index(
            "uq_containers_number",
            "shipment_id",
            "container_number",
            unique=True,
            postgresql_where=text("container_number IS NOT NULL AND archived_at IS NULL"),
        ),
        Index("ix_containers_tenant_number", "tenant_id", "container_number"),
    )

    shipment_id: Mapped[uuid.UUID] = mapped_column(
        ForeignKey("shipments.id", ondelete="CASCADE"), index=True
    )
    booking_id: Mapped[uuid.UUID | None] = mapped_column(
        ForeignKey("bookings.id", ondelete="SET NULL"), default=None
    )
    container_number: Mapped[str | None] = mapped_column(String(11), default=None)
    # ISO 6346 size-type: 22G1 (20' GP), 45G1 (40' HC), 22R1 (20' reefer) ...
    size_type: Mapped[str | None] = mapped_column(String(4), default=None)
    seal_numbers: Mapped[list[str]] = mapped_column(ARRAY(String(40)), default=list)
    tare_weight: Mapped[Decimal | None] = mapped_column(default=None)
    cargo_weight: Mapped[Decimal | None] = mapped_column(default=None)
    # SOLAS verified gross mass.
    vgm_weight: Mapped[Decimal | None] = mapped_column(default=None)
    weight_unit: Mapped[str | None] = mapped_column(String(8), default=None)
    vgm_method: Mapped[str | None] = mapped_column(String(16), default=None)
    vgm_submitted_at: Mapped[datetime | None] = mapped_column(default=None)
    is_reefer: Mapped[bool] = mapped_column(default=False)
    reefer_temp_c: Mapped[Decimal | None] = mapped_column(Numeric(5, 2), default=None)


class ContainerContent(UUIDPrimaryKeyMixin, TenantMixin, TimestampMixin, Base):
    """What went into each container (for the packing list, BL, VGM and DG declaration)."""

    __tablename__ = "container_contents"
    __table_args__ = (
        CheckConstraint("packages_count >= 0", name="packages_count"),
        CheckConstraint(
            "(net_weight IS NULL AND gross_weight IS NULL) OR weight_unit IS NOT NULL",
            name="weight_has_unit",
        ),
        CheckConstraint("volume IS NULL OR volume_unit IS NOT NULL", name="volume_has_unit"),
    )

    container_id: Mapped[uuid.UUID] = mapped_column(
        ForeignKey("containers.id", ondelete="CASCADE"), index=True
    )
    shipment_line_id: Mapped[uuid.UUID] = mapped_column(
        ForeignKey("shipment_lines.id", ondelete="CASCADE"), index=True
    )
    packages_count: Mapped[int]
    net_weight: Mapped[Decimal | None] = mapped_column(default=None)
    gross_weight: Mapped[Decimal | None] = mapped_column(default=None)
    weight_unit: Mapped[str | None] = mapped_column(String(8), default=None)
    volume: Mapped[Decimal | None] = mapped_column(default=None)
    volume_unit: Mapped[str | None] = mapped_column(String(8), default=None)


class Milestone(UUIDPrimaryKeyMixin, TenantMixin, TimestampMixin, Base):
    """One per shipment and code; recording it again updates the times."""

    __tablename__ = "milestones"
    __table_args__ = (
        enum_check("code", MilestoneCode),
        enum_check("source", MilestoneSource),
        _unlocode("location"),
        CheckConstraint(
            "planned_at IS NOT NULL OR actual_at IS NOT NULL", name="has_planned_or_actual"
        ),
        Index("uq_milestones_shipment_code", "shipment_id", "code", unique=True),
    )

    shipment_id: Mapped[uuid.UUID] = mapped_column(
        ForeignKey("shipments.id", ondelete="CASCADE"), index=True
    )
    code: Mapped[str] = mapped_column(String(32))
    planned_at: Mapped[datetime | None] = mapped_column(default=None)
    actual_at: Mapped[datetime | None] = mapped_column(default=None)
    location: Mapped[str | None] = mapped_column(String(5), default=None)
    source: Mapped[str] = mapped_column(String(16), default=MilestoneSource.MANUAL)
    note: Mapped[str | None] = mapped_column(Text, default=None)


class ShipmentTrackChange(UUIDPrimaryKeyMixin, TenantMixin, Base):
    """One status-track move (who, when, why), appended by the coordinator; never updated."""

    __tablename__ = "shipment_track_changes"
    __table_args__ = (
        enum_check("track", Track),
        enum_check("source", TrackChangeSource),
        enum_check("actor_type", ActorType),
        CheckConstraint("from_state <> to_state", name="moves"),
        Index("ix_shipment_track_changes_shipment", "shipment_id", "at", "id"),
    )

    shipment_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("shipments.id", ondelete="CASCADE"))
    track: Mapped[str] = mapped_column(String(16))
    from_state: Mapped[str] = mapped_column(String(16))
    to_state: Mapped[str] = mapped_column(String(16))
    source: Mapped[str] = mapped_column(String(16))
    reason: Mapped[str | None] = mapped_column(Text, default=None)
    # Derived moves: the facts that proved the new state (["milestone:SAILED"], ["invoice"] ...).
    evidence: Mapped[list[str]] = mapped_column(JSONB, default=list)
    # The proposal that caused it (`transition`, `milestone_recorded`, `tracks_refresh` ...).
    proposal: Mapped[str] = mapped_column(String(40))
    actor_type: Mapped[str] = mapped_column(String(16))
    actor_id: Mapped[uuid.UUID | None] = mapped_column(
        ForeignKey("users.id", ondelete="SET NULL"), default=None
    )
    at: Mapped[datetime]
