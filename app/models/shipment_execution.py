"""Shipment execution records (C2, ADRs 0090-0092): booking roll-over history, milestone revisions
(ETA revisions), VGM declarations, the packing list and its packages, transport documents.

All of them are part of the shipment aggregate: only `ShipmentCoordinator` writes them (ADR 0002).
"""

from __future__ import annotations

import uuid
from datetime import date, datetime
from decimal import Decimal
from typing import Any

from sqlalchemy import CheckConstraint, Date, ForeignKey, Index, String, Text, text
from sqlalchemy.dialects.postgresql import JSONB
from sqlalchemy.orm import Mapped, mapped_column

from app.core.constants import ActorType
from app.core.execution_constants import (
    BlForm,
    FreightTerms,
    PackingListStatus,
    ReleaseMethod,
    TransportDocumentLevel,
    TransportDocumentStatus,
    TransportDocumentType,
    VgmMassUnit,
)
from app.core.shipment_constants import MilestoneSource, VgmMethod
from app.db.base import (
    AuditMixin,
    Base,
    TenantMixin,
    TimestampMixin,
    UUIDPrimaryKeyMixin,
    enum_check,
)


class BookingRollover(UUIDPrimaryKeyMixin, TenantMixin, TimestampMixin, AuditMixin, Base):
    """The carrier moved the booking to another vessel or sailing: what it was, what it became and
    why. The booking row keeps its number and holds the new schedule (ADR 0090)."""

    __tablename__ = "booking_rollovers"
    __table_args__ = (Index("ix_booking_rollovers_booking", "booking_id", "rolled_at"),)

    shipment_id: Mapped[uuid.UUID] = mapped_column(
        ForeignKey("shipments.id", ondelete="CASCADE"), index=True
    )
    booking_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("bookings.id", ondelete="CASCADE"))
    from_vessel_name: Mapped[str | None] = mapped_column(String(120), default=None)
    from_voyage_no: Mapped[str | None] = mapped_column(String(32), default=None)
    from_etd: Mapped[datetime | None] = mapped_column(default=None)
    from_eta: Mapped[datetime | None] = mapped_column(default=None)
    to_vessel_name: Mapped[str | None] = mapped_column(String(120), default=None)
    to_voyage_no: Mapped[str | None] = mapped_column(String(32), default=None)
    to_etd: Mapped[datetime | None] = mapped_column(default=None)
    to_eta: Mapped[datetime | None] = mapped_column(default=None)
    # Cut-offs before and after, `{kind: iso time}` (the timers follow the new ones).
    cutoffs_before: Mapped[dict[str, Any]] = mapped_column(JSONB, default=dict)
    cutoffs_after: Mapped[dict[str, Any]] = mapped_column(JSONB, default=dict)
    reason: Mapped[str] = mapped_column(Text)
    rolled_at: Mapped[datetime]


class MilestoneRevision(UUIDPrimaryKeyMixin, TenantMixin, Base):
    """One change of a milestone's planned or actual time (ETA revisions, SHP-03h). Appended by the
    coordinator; never updated."""

    __tablename__ = "milestone_revisions"
    __table_args__ = (
        enum_check("source", MilestoneSource),
        enum_check("actor_type", ActorType),
        Index("ix_milestone_revisions_milestone", "milestone_id", "revised_at", "id"),
    )

    shipment_id: Mapped[uuid.UUID] = mapped_column(
        ForeignKey("shipments.id", ondelete="CASCADE"), index=True
    )
    milestone_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("milestones.id", ondelete="CASCADE"))
    code: Mapped[str] = mapped_column(String(32))
    planned_before: Mapped[datetime | None] = mapped_column(default=None)
    planned_after: Mapped[datetime | None] = mapped_column(default=None)
    actual_before: Mapped[datetime | None] = mapped_column(default=None)
    actual_after: Mapped[datetime | None] = mapped_column(default=None)
    remark: Mapped[str | None] = mapped_column(Text, default=None)
    source: Mapped[str] = mapped_column(String(16))
    actor_type: Mapped[str] = mapped_column(String(16))
    actor_id: Mapped[uuid.UUID | None] = mapped_column(
        ForeignKey("users.id", ondelete="SET NULL"), default=None
    )
    revised_at: Mapped[datetime]


class VgmDeclaration(UUIDPrimaryKeyMixin, TenantMixin, TimestampMixin, AuditMixin, Base):
    """The shipper's verified gross mass of one packed container (SOLAS VI/2, ADR 0091). Declaring
    again supersedes the current one; the document keeps one lineage per container."""

    __tablename__ = "vgm_declarations"
    __table_args__ = (
        enum_check("method", VgmMethod),
        enum_check("mass_unit", VgmMassUnit),
        CheckConstraint("verified_gross_mass > 0", name="vgm_positive"),
        CheckConstraint("tare_mass IS NULL OR tare_mass > 0", name="tare_positive"),
        CheckConstraint("cargo_mass IS NULL OR cargo_mass > 0", name="cargo_positive"),
        CheckConstraint("packing_mass IS NULL OR packing_mass >= 0", name="packing_not_negative"),
        CheckConstraint(
            "max_gross_mass IS NULL OR verified_gross_mass <= max_gross_mass",
            name="within_max_gross",
        ),
        CheckConstraint(
            "method <> 'method_2' OR (tare_mass IS NOT NULL AND cargo_mass IS NOT NULL)",
            name="method_2_has_parts",
        ),
        CheckConstraint("is_current OR superseded_at IS NOT NULL", name="superseded_has_time"),
        Index(
            "uq_vgm_declarations_current",
            "container_id",
            unique=True,
            postgresql_where=text("is_current"),
        ),
    )

    shipment_id: Mapped[uuid.UUID] = mapped_column(
        ForeignKey("shipments.id", ondelete="CASCADE"), index=True
    )
    container_id: Mapped[uuid.UUID] = mapped_column(
        ForeignKey("containers.id", ondelete="CASCADE"), index=True
    )
    container_number: Mapped[str] = mapped_column(String(11))
    method: Mapped[str] = mapped_column(String(16))
    verified_gross_mass: Mapped[Decimal]
    mass_unit: Mapped[str] = mapped_column(String(3))
    # Method 2: the parts that add up to the VGM (cargo items with their packaging, pallets /
    # dunnage / securing material, the container's tare).
    tare_mass: Mapped[Decimal | None] = mapped_column(default=None)
    cargo_mass: Mapped[Decimal | None] = mapped_column(default=None)
    packing_mass: Mapped[Decimal | None] = mapped_column(default=None)
    # The CSC safety approval plate's maximum gross mass, when the person gave it (SOLAS VI/5).
    max_gross_mass: Mapped[Decimal | None] = mapped_column(default=None)
    # Method 1: when and where it was weighed, and the weighbridge ticket / certificate.
    weighed_at: Mapped[datetime | None] = mapped_column(default=None)
    weighing_place: Mapped[str | None] = mapped_column(String(200), default=None)
    weighing_reference: Mapped[str | None] = mapped_column(String(100), default=None)
    # Method 2: the competent authority's certification / approval of the shipper's method.
    method_approval_reference: Mapped[str | None] = mapped_column(String(100), default=None)
    # MSC.1/Circ.1475 §6.2: signed by a person duly authorised by the shipper.
    signatory_name: Mapped[str] = mapped_column(String(200))
    signatory_position: Mapped[str | None] = mapped_column(String(120), default=None)
    signed_at: Mapped[datetime]
    # Sent to the carrier (or terminal); every live container submitted -> VGM_SUBMITTED.
    submitted_at: Mapped[datetime | None] = mapped_column(default=None)
    is_current: Mapped[bool] = mapped_column(default=True)
    superseded_at: Mapped[datetime | None] = mapped_column(default=None)
    doc_number: Mapped[str | None] = mapped_column(String(64), default=None)
    document_id: Mapped[uuid.UUID | None] = mapped_column(
        ForeignKey("documents.id", ondelete="RESTRICT"), default=None
    )
    generated_document_id: Mapped[uuid.UUID | None] = mapped_column(
        ForeignKey("generated_documents.id", ondelete="RESTRICT"), default=None
    )


class PackingList(UUIDPrimaryKeyMixin, TenantMixin, TimestampMixin, AuditMixin, Base):
    """The shipment's packing list being built (SHP-11, ADR 0092): one per shipment."""

    __tablename__ = "packing_lists"
    __table_args__ = (
        enum_check("status", PackingListStatus),
        CheckConstraint(
            "total_net_weight_kg IS NULL OR total_net_weight_kg >= 0", name="net_not_negative"
        ),
        CheckConstraint(
            "total_gross_weight_kg IS NULL OR total_gross_weight_kg >= 0",
            name="gross_not_negative",
        ),
        CheckConstraint(
            "total_volume_m3 IS NULL OR total_volume_m3 >= 0", name="volume_not_negative"
        ),
        CheckConstraint(
            "(total_net_weight_kg IS NULL AND total_gross_weight_kg IS NULL"
            " AND total_volume_m3 IS NULL) OR override_reason IS NOT NULL",
            name="override_has_reason",
        ),
        CheckConstraint("status <> 'final' OR finalized_at IS NOT NULL", name="final_has_time"),
        CheckConstraint("revision >= 0", name="revision_not_negative"),
    )

    shipment_id: Mapped[uuid.UUID] = mapped_column(
        ForeignKey("shipments.id", ondelete="CASCADE"), unique=True
    )
    status: Mapped[str] = mapped_column(String(8), default=PackingListStatus.DRAFT)
    # Default shipping marks printed when a package row has none.
    shipping_marks: Mapped[str | None] = mapped_column(Text, default=None)
    notes: Mapped[str | None] = mapped_column(Text, default=None)
    # Totals a person declares instead of the computed ones (kg, m³), with why.
    total_net_weight_kg: Mapped[Decimal | None] = mapped_column(default=None)
    total_gross_weight_kg: Mapped[Decimal | None] = mapped_column(default=None)
    total_volume_m3: Mapped[Decimal | None] = mapped_column(default=None)
    override_reason: Mapped[str | None] = mapped_column(Text, default=None)
    # How many times it was finalized (a revision re-opens it with a reason).
    revision: Mapped[int] = mapped_column(default=0)
    revision_reason: Mapped[str | None] = mapped_column(Text, default=None)
    finalized_at: Mapped[datetime | None] = mapped_column(default=None)
    finalized_by: Mapped[uuid.UUID | None] = mapped_column(
        ForeignKey("users.id", ondelete="SET NULL"), default=None
    )
    document_id: Mapped[uuid.UUID | None] = mapped_column(
        ForeignKey("documents.id", ondelete="RESTRICT"), default=None
    )
    generated_document_id: Mapped[uuid.UUID | None] = mapped_column(
        ForeignKey("generated_documents.id", ondelete="RESTRICT"), default=None
    )


class PackingListPackage(UUIDPrimaryKeyMixin, TenantMixin, TimestampMixin, Base):
    """A range of identical packages of one cargo line (packages 1-40: 25 kg bags, batch B7,
    container MSCU…). Weights and dimensions are per package; totals are derived."""

    __tablename__ = "packing_list_packages"
    __table_args__ = (
        CheckConstraint("package_from >= 1", name="from_positive"),
        CheckConstraint("package_to >= package_from", name="range_order"),
        CheckConstraint(
            "quantity_per_package IS NULL OR quantity_per_package > 0", name="quantity_positive"
        ),
        CheckConstraint(
            "quantity_per_package IS NULL OR quantity_unit IS NOT NULL", name="quantity_has_unit"
        ),
        CheckConstraint(
            "(net_weight_per_package IS NULL AND gross_weight_per_package IS NULL)"
            " OR weight_unit IS NOT NULL",
            name="weight_has_unit",
        ),
        CheckConstraint(
            "(length IS NULL AND width IS NULL AND height IS NULL)"
            " OR (length IS NOT NULL AND width IS NOT NULL AND height IS NOT NULL"
            " AND dimension_unit IS NOT NULL)",
            name="dimensions_complete",
        ),
        CheckConstraint(
            "volume_per_package IS NULL OR volume_unit IS NOT NULL", name="volume_has_unit"
        ),
        CheckConstraint(
            "volume_per_package IS NULL OR length IS NULL", name="volume_or_dimensions"
        ),
        Index("ix_packing_list_packages_list", "packing_list_id", "seq"),
    )

    packing_list_id: Mapped[uuid.UUID] = mapped_column(
        ForeignKey("packing_lists.id", ondelete="CASCADE")
    )
    seq: Mapped[int]
    shipment_line_id: Mapped[uuid.UUID] = mapped_column(
        ForeignKey("shipment_lines.id", ondelete="RESTRICT"), index=True
    )
    container_id: Mapped[uuid.UUID | None] = mapped_column(
        ForeignKey("containers.id", ondelete="RESTRICT"), default=None, index=True
    )
    package_from: Mapped[int]
    package_to: Mapped[int]
    # UN/ECE Rec 21 (BG bags, CT cartons, PX pallets ...)
    package_type: Mapped[str | None] = mapped_column(String(8), default=None)
    marks: Mapped[str | None] = mapped_column(Text, default=None)
    batch: Mapped[str | None] = mapped_column(String(64), default=None)
    pallet_no: Mapped[str | None] = mapped_column(String(32), default=None)
    quantity_per_package: Mapped[Decimal | None] = mapped_column(default=None)
    quantity_unit: Mapped[str | None] = mapped_column(String(8), default=None)
    net_weight_per_package: Mapped[Decimal | None] = mapped_column(default=None)
    gross_weight_per_package: Mapped[Decimal | None] = mapped_column(default=None)
    weight_unit: Mapped[str | None] = mapped_column(String(8), default=None)
    length: Mapped[Decimal | None] = mapped_column(default=None)
    width: Mapped[Decimal | None] = mapped_column(default=None)
    height: Mapped[Decimal | None] = mapped_column(default=None)
    dimension_unit: Mapped[str | None] = mapped_column(String(8), default=None)
    volume_per_package: Mapped[Decimal | None] = mapped_column(default=None)
    volume_unit: Mapped[str | None] = mapped_column(String(8), default=None)
    # The product packing the per-package figures came from, when one was used (ADR 0092).
    product_packing_id: Mapped[uuid.UUID | None] = mapped_column(
        ForeignKey("product_packings.id", ondelete="SET NULL"), default=None
    )


class TransportDocument(UUIDPrimaryKeyMixin, TenantMixin, TimestampMixin, AuditMixin, Base):
    """A bill of lading, air waybill or consignment note of the shipment (SHP-14, ADR 0090). Its
    status is a fact the documents track reads (required-document status, `released`)."""

    __tablename__ = "transport_documents"
    __table_args__ = (
        enum_check("document_type_code", TransportDocumentType),
        enum_check("level", TransportDocumentLevel),
        enum_check("status", TransportDocumentStatus),
        enum_check("bl_form", BlForm, nullable=True),
        enum_check("freight_terms", FreightTerms, nullable=True),
        enum_check("release_method", ReleaseMethod, nullable=True),
        CheckConstraint("bl_form IS NULL OR document_type_code = 'BL'", name="bl_form_on_bl"),
        CheckConstraint("originals_count IS NULL OR originals_count >= 0", name="originals"),
        CheckConstraint("copies_count IS NULL OR copies_count >= 0", name="copies"),
        CheckConstraint(
            "status NOT IN ('issued', 'released') OR issued_at IS NOT NULL", name="issued_has_time"
        ),
        CheckConstraint(
            "status <> 'released' OR (released_at IS NOT NULL AND release_method IS NOT NULL)",
            name="released_has_method",
        ),
        Index(
            "uq_transport_documents_number",
            "shipment_id",
            "document_type_code",
            "number",
            unique=True,
            postgresql_where=text("number IS NOT NULL"),
        ),
        Index("ix_transport_documents_tenant_number", "tenant_id", "number"),
    )

    shipment_id: Mapped[uuid.UUID] = mapped_column(
        ForeignKey("shipments.id", ondelete="CASCADE"), index=True
    )
    booking_id: Mapped[uuid.UUID | None] = mapped_column(
        ForeignKey("bookings.id", ondelete="SET NULL"), default=None
    )
    document_type_code: Mapped[str] = mapped_column(String(8))
    level: Mapped[str] = mapped_column(String(8), default=TransportDocumentLevel.MASTER)
    number: Mapped[str | None] = mapped_column(String(64), default=None)
    # The carrier, or the forwarder for a house document.
    issuer_id: Mapped[uuid.UUID | None] = mapped_column(ForeignKey("parties.id"), default=None)
    status: Mapped[str] = mapped_column(String(16), default=TransportDocumentStatus.DRAFT)
    bl_form: Mapped[str | None] = mapped_column(String(16), default=None)
    originals_count: Mapped[int | None] = mapped_column(default=None)
    copies_count: Mapped[int | None] = mapped_column(default=None)
    freight_terms: Mapped[str | None] = mapped_column(String(8), default=None)
    place_of_issue: Mapped[str | None] = mapped_column(String(200), default=None)
    issue_date: Mapped[date | None] = mapped_column(Date, default=None)
    # The shipped-on-board date (notation or pre-printed) of a bill of lading.
    on_board_date: Mapped[date | None] = mapped_column(Date, default=None)
    # The draft the carrier sent and the issued copy, as documents of the shipment.
    draft_document_id: Mapped[uuid.UUID | None] = mapped_column(
        ForeignKey("documents.id", ondelete="RESTRICT"), default=None
    )
    document_id: Mapped[uuid.UUID | None] = mapped_column(
        ForeignKey("documents.id", ondelete="RESTRICT"), default=None
    )
    draft_received_at: Mapped[datetime]
    draft_approved_at: Mapped[datetime | None] = mapped_column(default=None)
    draft_approved_by: Mapped[uuid.UUID | None] = mapped_column(
        ForeignKey("users.id", ondelete="SET NULL"), default=None
    )
    issued_at: Mapped[datetime | None] = mapped_column(default=None)
    released_at: Mapped[datetime | None] = mapped_column(default=None)
    release_method: Mapped[str | None] = mapped_column(String(24), default=None)
    # Courier waybill, telex release or bank reference.
    release_reference: Mapped[str | None] = mapped_column(String(100), default=None)
    released_to_id: Mapped[uuid.UUID | None] = mapped_column(ForeignKey("parties.id"), default=None)
    # Corrections we asked the carrier for on the draft.
    amendment_notes: Mapped[str | None] = mapped_column(Text, default=None)
    notes: Mapped[str | None] = mapped_column(Text, default=None)
