"""Buying and stock (ADRs 0139-0141): goods receipts against purchase orders, lots and the stock
ledger, allocations of lots to order and shipment lines, supplier bills matched to purchase orders
and receipts, and the workspace's purchasing settings.

Quantities are NUMERIC(18,4) with their UN/ECE Rec 20 unit next to them; lots count in the
product's own unit. Money is NUMERIC(18,4) in the bill's currency (the purchase order's).
`location_id` is a masters-ext `locations.id`; receipts, lots and bills belong to a legal entity
(ADR 0130): a receipt and a bill follow their purchase order, a lot its receipt (else its location).
"""

from __future__ import annotations

import uuid
from datetime import date, datetime
from decimal import Decimal
from typing import Any

from sqlalchemy import (
    CheckConstraint,
    Computed,
    Date,
    ForeignKey,
    Index,
    String,
    Text,
    UniqueConstraint,
    Uuid,
    text,
)
from sqlalchemy.dialects.postgresql import JSONB
from sqlalchemy.orm import Mapped, mapped_column

from app.core.buying_constants import (
    AllocationStatus,
    AllocationTarget,
    BillAllocationSubject,
    CostCategory,
    GoodsReceiptStatus,
    LotSource,
    LotStatus,
    MatchStatus,
    MatchType,
    MovementKind,
    ReceiptDestination,
    VendorBillKind,
    VendorBillStatus,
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


def _trgm(table: str, column: str) -> Index:
    """Cross-record search by number (ADR 0075)."""
    return Index(
        f"ix_{table}_{column}_trgm",
        column,
        postgresql_using="gin",
        postgresql_ops={column: "gin_trgm_ops"},
    )


def _place_checks() -> tuple[CheckConstraint, ...]:
    return (
        enum_check("destination", ReceiptDestination),
        CheckConstraint(
            "(destination = 'container') = (container_id IS NOT NULL)",
            name="container_destination",
        ),
        CheckConstraint(
            "destination <> 'warehouse' OR location_id IS NOT NULL", name="warehouse_location"
        ),
    )


# ---------------------------------------------------------------- goods receipts


class GoodsReceipt(
    EntityScopedMixin,
    UUIDPrimaryKeyMixin,
    TenantMixin,
    TimestampMixin,
    AuditMixin,
    VersionMixin,
    Base,
):
    """Goods that arrived against a purchase order (GRN-01). Posted when recorded; reversed with a
    reason, never edited in quantity (ADR 0139)."""

    __tablename__ = "goods_receipts"
    __table_args__ = (
        UniqueConstraint("tenant_id", "ref", name="uq_goods_receipts_tenant_ref"),
        enum_check("status", GoodsReceiptStatus),
        *_place_checks(),
        CheckConstraint(
            "(status = 'reversed') = (reversed_at IS NOT NULL AND reversal_reason IS NOT NULL)",
            name="reversal_has_reason",
        ),
        Index("ix_goods_receipts_list", "tenant_id", "received_on", "id"),
        _trgm("goods_receipts", "ref"),
    )

    ref: Mapped[str] = mapped_column(String(64))
    status: Mapped[str] = mapped_column(String(16), default=GoodsReceiptStatus.POSTED)
    purchase_order_id: Mapped[uuid.UUID] = mapped_column(
        ForeignKey("purchase_orders.id", ondelete="RESTRICT"), index=True
    )
    supplier_id: Mapped[uuid.UUID] = mapped_column(
        ForeignKey("parties.id", ondelete="RESTRICT"), index=True
    )
    received_on: Mapped[date] = mapped_column(Date)
    destination: Mapped[str] = mapped_column(String(16))
    # A live masters-ext location (warehouse, plant) of the receipt's entity; the bin or area is
    # free text.
    location_id: Mapped[uuid.UUID | None] = mapped_column(
        ForeignKey("locations.id", ondelete="RESTRICT"), default=None, index=True
    )
    location_label: Mapped[str | None] = mapped_column(String(200), default=None)
    # Straight into a shipment's container (factory stuffing).
    container_id: Mapped[uuid.UUID | None] = mapped_column(
        ForeignKey("containers.id", ondelete="RESTRICT"), default=None, index=True
    )
    # The supplier's delivery note, BL or AWB number.
    delivery_reference: Mapped[str | None] = mapped_column(String(100), default=None)
    notes: Mapped[str | None] = mapped_column(Text, default=None)
    reversed_at: Mapped[datetime | None] = mapped_column(default=None)
    reversed_by: Mapped[uuid.UUID | None] = mapped_column(default=None)
    reversal_reason: Mapped[str | None] = mapped_column(String(500), default=None)


class GoodsReceiptLine(UUIDPrimaryKeyMixin, TenantMixin, TimestampMixin, Base):
    """One PO line (one batch of it) on a receipt: quantities as counted, and in the PO line's
    unit."""

    __tablename__ = "goods_receipt_lines"
    __table_args__ = (
        UniqueConstraint("goods_receipt_id", "line_no", name="uq_goods_receipt_lines_line_no"),
        CheckConstraint("line_no >= 1", name="line_no_positive"),
        CheckConstraint(
            "received_qty > 0 AND accepted_qty >= 0 AND rejected_qty >= 0"
            " AND received_qty = accepted_qty + rejected_qty",
            name="quantities_add_up",
        ),
        CheckConstraint(
            "po_received_qty > 0 AND po_accepted_qty >= 0 AND po_rejected_qty >= 0"
            " AND po_received_qty = po_accepted_qty + po_rejected_qty",
            name="po_quantities_add_up",
        ),
        CheckConstraint(
            "rejected_qty = 0 OR rejection_reason IS NOT NULL", name="rejection_has_reason"
        ),
    )

    goods_receipt_id: Mapped[uuid.UUID] = mapped_column(
        ForeignKey("goods_receipts.id", ondelete="CASCADE"), index=True
    )
    line_no: Mapped[int] = mapped_column()
    purchase_order_line_id: Mapped[uuid.UUID] = mapped_column(
        ForeignKey("purchase_order_lines.id", ondelete="RESTRICT"), index=True
    )
    product_id: Mapped[uuid.UUID] = mapped_column(
        ForeignKey("products.id", ondelete="RESTRICT"), index=True
    )
    unit: Mapped[str] = mapped_column(String(8))
    received_qty: Mapped[Decimal] = mapped_column()
    accepted_qty: Mapped[Decimal] = mapped_column()
    rejected_qty: Mapped[Decimal] = mapped_column()
    po_unit: Mapped[str] = mapped_column(String(8))
    po_received_qty: Mapped[Decimal] = mapped_column()
    po_accepted_qty: Mapped[Decimal] = mapped_column()
    po_rejected_qty: Mapped[Decimal] = mapped_column()
    rejection_reason: Mapped[str | None] = mapped_column(String(500), default=None)


# ---------------------------------------------------------------- lots and the ledger


class Lot(
    EntityScopedMixin,
    UUIDPrimaryKeyMixin,
    TenantMixin,
    TimestampMixin,
    AuditMixin,
    VersionMixin,
    Base,
):
    """One batch of one product in one place, in the product's own unit (ADR 0140)."""

    __tablename__ = "lots"
    __table_args__ = (
        UniqueConstraint("tenant_id", "ref", name="uq_lots_tenant_ref"),
        enum_check("status", LotStatus),
        enum_check("source", LotSource),
        *_place_checks(),
        CheckConstraint("received_qty >= 0", name="received_not_negative"),
        CheckConstraint("on_hand_qty >= 0", name="on_hand_not_negative"),
        CheckConstraint(
            "allocated_qty >= 0 AND allocated_qty <= on_hand_qty", name="allocated_range"
        ),
        CheckConstraint(
            "manufactured_on IS NULL OR expires_on IS NULL OR manufactured_on <= expires_on",
            name="dates_in_order",
        ),
        CheckConstraint(
            "(source = 'receipt') = (goods_receipt_id IS NOT NULL)", name="receipt_source"
        ),
        CheckConstraint("(unit_cost IS NULL) = (cost_currency IS NULL)", name="cost_has_currency"),
        CheckConstraint("unit_cost IS NULL OR unit_cost >= 0", name="unit_cost_non_negative"),
        CheckConstraint(
            "cost_currency IS NULL OR cost_currency ~ '^[A-Z]{3}$'", name="cost_currency_format"
        ),
        CheckConstraint(
            "origin_country IS NULL OR origin_country ~ '^[A-Z]{2}$'", name="origin_format"
        ),
        CheckConstraint("status <> 'on_hold' OR hold_reason IS NOT NULL", name="hold_has_reason"),
        CheckConstraint(
            "status <> 'reversed' OR (on_hand_qty = 0 AND allocated_qty = 0)",
            name="reversed_is_empty",
        ),
        Index("ix_lots_fefo", "tenant_id", "product_id", "expiry_sort", "id"),
        Index("ix_lots_place", "tenant_id", "place_id"),
        Index("ix_lots_expiry", "tenant_id", "expiry_sort", "id"),
        _trgm("lots", "ref"),
        _trgm("lots", "batch_number"),
    )

    ref: Mapped[str] = mapped_column(String(64))
    product_id: Mapped[uuid.UUID] = mapped_column(
        ForeignKey("products.id", ondelete="RESTRICT"), index=True
    )
    # The product's own unit (UN/ECE Rec 20).
    unit: Mapped[str] = mapped_column(String(8))
    status: Mapped[str] = mapped_column(String(16), default=LotStatus.AVAILABLE)
    hold_reason: Mapped[str | None] = mapped_column(String(500), default=None)
    source: Mapped[str] = mapped_column(String(16))
    # The supplier's batch number.
    batch_number: Mapped[str | None] = mapped_column(String(100), default=None)
    manufactured_on: Mapped[date | None] = mapped_column(Date, default=None)
    expires_on: Mapped[date | None] = mapped_column(Date, default=None)
    # Lots without an expiry sort last (FEFO, lists).
    expiry_sort: Mapped[date] = mapped_column(
        Date, Computed("COALESCE(expires_on, DATE '9999-12-31')", persisted=True)
    )
    origin_country: Mapped[str | None] = mapped_column(String(2), default=None)
    supplier_id: Mapped[uuid.UUID | None] = mapped_column(
        ForeignKey("parties.id", ondelete="RESTRICT"), default=None, index=True
    )
    goods_receipt_id: Mapped[uuid.UUID | None] = mapped_column(
        ForeignKey("goods_receipts.id", ondelete="RESTRICT"), default=None, index=True
    )
    goods_receipt_line_id: Mapped[uuid.UUID | None] = mapped_column(
        ForeignKey("goods_receipt_lines.id", ondelete="RESTRICT"), default=None, index=True
    )
    purchase_order_line_id: Mapped[uuid.UUID | None] = mapped_column(
        ForeignKey("purchase_order_lines.id", ondelete="RESTRICT"), default=None, index=True
    )
    destination: Mapped[str] = mapped_column(String(16))
    location_id: Mapped[uuid.UUID | None] = mapped_column(
        ForeignKey("locations.id", ondelete="RESTRICT"), default=None
    )
    location_label: Mapped[str | None] = mapped_column(String(200), default=None)
    container_id: Mapped[uuid.UUID | None] = mapped_column(
        ForeignKey("containers.id", ondelete="RESTRICT"), default=None
    )
    # Where the lot is: its container, or its location.
    place_id: Mapped[uuid.UUID] = mapped_column(
        Uuid(), Computed("COALESCE(container_id, location_id)", persisted=True)
    )
    received_qty: Mapped[Decimal] = mapped_column()
    on_hand_qty: Mapped[Decimal] = mapped_column()
    allocated_qty: Mapped[Decimal] = mapped_column(default=Decimal(0))
    # The purchase price per unit of the lot (a cost, ADR 0025); landed cost is import-core's.
    unit_cost: Mapped[Decimal | None] = mapped_column(default=None)
    cost_currency: Mapped[str | None] = mapped_column(String(3), default=None)
    notes: Mapped[str | None] = mapped_column(Text, default=None)


class LotAllocation(UUIDPrimaryKeyMixin, TenantMixin, TimestampMixin, AuditMixin, Base):
    """Part of a lot reserved for a sales-order line or a shipment line (STK-03)."""

    __tablename__ = "lot_allocations"
    __table_args__ = (
        enum_check("target", AllocationTarget),
        enum_check("status", AllocationStatus),
        CheckConstraint("quantity > 0", name="quantity_positive"),
        CheckConstraint("issued_qty >= 0 AND issued_qty <= quantity", name="issued_range"),
        CheckConstraint("entered_qty > 0", name="entered_positive"),
        CheckConstraint(
            "target <> 'sales_order_line' OR (shipment_line_id IS NULL AND shipment_id IS NULL)",
            name="order_target",
        ),
        CheckConstraint(
            "target <> 'shipment_line' OR (sales_order_line_id IS NULL AND sales_order_id IS NULL)",
            name="shipment_target",
        ),
        CheckConstraint(
            "(status = 'released') = (released_at IS NOT NULL)", name="release_has_time"
        ),
        CheckConstraint("status <> 'consumed' OR issued_qty = quantity", name="consumed_is_issued"),
        Index("ix_lot_allocations_lot", "tenant_id", "lot_id", "created_at"),
    )

    lot_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("lots.id", ondelete="RESTRICT"))
    product_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("products.id", ondelete="RESTRICT"))
    target: Mapped[str] = mapped_column(String(24))
    # Targets can disappear (an amended order line): the allocation keeps its reference.
    sales_order_id: Mapped[uuid.UUID | None] = mapped_column(
        ForeignKey("sales_orders.id", ondelete="SET NULL"), default=None, index=True
    )
    sales_order_line_id: Mapped[uuid.UUID | None] = mapped_column(
        ForeignKey("sales_order_lines.id", ondelete="SET NULL"), default=None, index=True
    )
    shipment_id: Mapped[uuid.UUID | None] = mapped_column(
        ForeignKey("shipments.id", ondelete="SET NULL"), default=None, index=True
    )
    shipment_line_id: Mapped[uuid.UUID | None] = mapped_column(
        ForeignKey("shipment_lines.id", ondelete="SET NULL"), default=None, index=True
    )
    target_ref: Mapped[str] = mapped_column(String(120))
    # In the lot's unit; `entered_*` as the person typed it.
    quantity: Mapped[Decimal] = mapped_column()
    issued_qty: Mapped[Decimal] = mapped_column(default=Decimal(0))
    entered_qty: Mapped[Decimal] = mapped_column()
    entered_unit: Mapped[str] = mapped_column(String(8))
    status: Mapped[str] = mapped_column(String(16), default=AllocationStatus.ACTIVE)
    note: Mapped[str | None] = mapped_column(String(500), default=None)
    released_at: Mapped[datetime | None] = mapped_column(default=None)
    released_by: Mapped[uuid.UUID | None] = mapped_column(default=None)
    release_reason: Mapped[str | None] = mapped_column(String(500), default=None)


class StockMovement(UUIDPrimaryKeyMixin, TenantMixin, TimestampMixin, Base):
    """Append-only ledger of what changed a lot's on-hand quantity (STK-02 movements)."""

    __tablename__ = "stock_movements"
    __table_args__ = (
        enum_check("kind", MovementKind),
        CheckConstraint("quantity <> 0", name="quantity_not_zero"),
        CheckConstraint("balance_after >= 0", name="balance_not_negative"),
        Index("ix_stock_movements_lot", "tenant_id", "lot_id", "created_at", "id"),
    )

    lot_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("lots.id", ondelete="RESTRICT"))
    product_id: Mapped[uuid.UUID] = mapped_column(
        ForeignKey("products.id", ondelete="RESTRICT"), index=True
    )
    kind: Mapped[str] = mapped_column(String(24))
    # Signed, in the lot's unit.
    quantity: Mapped[Decimal] = mapped_column()
    unit: Mapped[str] = mapped_column(String(8))
    balance_after: Mapped[Decimal] = mapped_column()
    occurred_on: Mapped[date] = mapped_column(Date)
    reason: Mapped[str | None] = mapped_column(String(500), default=None)
    reference: Mapped[str | None] = mapped_column(String(120), default=None)
    goods_receipt_id: Mapped[uuid.UUID | None] = mapped_column(
        ForeignKey("goods_receipts.id", ondelete="RESTRICT"), default=None, index=True
    )
    allocation_id: Mapped[uuid.UUID | None] = mapped_column(
        ForeignKey("lot_allocations.id", ondelete="RESTRICT"), default=None, index=True
    )
    created_by: Mapped[uuid.UUID | None] = mapped_column(default=None)


# ---------------------------------------------------------------- supplier bills


class VendorBill(
    EntityScopedMixin,
    UUIDPrimaryKeyMixin,
    TenantMixin,
    TimestampMixin,
    AuditMixin,
    VersionMixin,
    ArchiveMixin,
    Base,
):
    """A supplier's bill: for goods against a purchase order, matched 2-way or 3-way (ADR 0141),
    or for a service (no purchase order, no match), its lines charged to shipments and sales
    orders (ADR 0370)."""

    __tablename__ = "vendor_bills"
    __table_args__ = (
        UniqueConstraint("tenant_id", "ref", name="uq_vendor_bills_tenant_ref"),
        # The supplier's bill number once per supplier among live bills.
        Index(
            "uq_vendor_bills_supplier_number",
            "tenant_id",
            "supplier_id",
            "supplier_bill_key",
            unique=True,
            postgresql_where=text("status <> 'cancelled' AND archived_at IS NULL"),
        ),
        enum_check("status", VendorBillStatus),
        enum_check("match_type", MatchType),
        enum_check("match_status", MatchStatus),
        enum_check("kind", VendorBillKind),
        # Goods bills stay as strict as before (ADR 0370): a purchase order and a real match.
        CheckConstraint(
            "kind = 'service' OR purchase_order_id IS NOT NULL", name="goods_has_order"
        ),
        CheckConstraint("kind = 'goods' OR purchase_order_id IS NULL", name="service_has_no_order"),
        CheckConstraint("(kind = 'service') = (match_type = 'none')", name="kind_match_type"),
        CheckConstraint(
            "(kind = 'service') = (match_status = 'not_applicable')", name="kind_match_status"
        ),
        CheckConstraint(
            "kind = 'goods' OR (freight_amount = 0 AND other_charges_amount = 0"
            " AND stated_total_amount IS NULL)",
            name="service_no_charges",
        ),
        CheckConstraint("currency ~ '^[A-Z]{3}$'", name="currency_format"),
        CheckConstraint(
            "subtotal_amount >= 0 AND freight_amount >= 0 AND other_charges_amount >= 0"
            " AND tax_amount >= 0",
            name="amounts_non_negative",
        ),
        CheckConstraint(
            "total_amount = subtotal_amount + freight_amount + other_charges_amount + tax_amount",
            name="total_is_sum",
        ),
        CheckConstraint(
            "settled_amount >= 0 AND settled_amount <= total_amount", name="settled_range"
        ),
        CheckConstraint(
            "outstanding_amount = total_amount - settled_amount", name="outstanding_is_balance"
        ),
        CheckConstraint(
            "stated_total_amount IS NULL OR stated_total_amount >= 0", name="stated_non_negative"
        ),
        CheckConstraint("due_date IS NULL OR due_date >= bill_date", name="due_after_bill"),
        CheckConstraint(
            "status <> 'cancelled' OR status_reason IS NOT NULL", name="cancel_has_reason"
        ),
        CheckConstraint(
            "status IN ('draft', 'cancelled') OR approved_at IS NOT NULL",
            name="approved_has_time",
        ),
        CheckConstraint("status <> 'paid' OR outstanding_amount = 0", name="paid_is_settled"),
        Index("ix_vendor_bills_list", "tenant_id", "status", "created_at"),
        Index("ix_vendor_bills_kind", "tenant_id", "kind", "created_at"),
        _trgm("vendor_bills", "ref"),
        _trgm("vendor_bills", "supplier_bill_number"),
    )

    ref: Mapped[str] = mapped_column(String(64))
    status: Mapped[str] = mapped_column(String(16), default=VendorBillStatus.DRAFT)
    kind: Mapped[str] = mapped_column(
        String(16), default=VendorBillKind.GOODS, server_default=text("'goods'")
    )
    supplier_id: Mapped[uuid.UUID] = mapped_column(
        ForeignKey("parties.id", ondelete="RESTRICT"), index=True
    )
    # NULL on a service bill only.
    purchase_order_id: Mapped[uuid.UUID | None] = mapped_column(
        ForeignKey("purchase_orders.id", ondelete="RESTRICT"), index=True
    )
    supplier_bill_number: Mapped[str] = mapped_column(String(100))
    # Upper-case, without spaces: what the duplicate check compares.
    supplier_bill_key: Mapped[str] = mapped_column(String(100))
    bill_date: Mapped[date] = mapped_column(Date)
    due_date: Mapped[date | None] = mapped_column(Date, default=None)
    currency: Mapped[str] = mapped_column(String(3))
    match_type: Mapped[str] = mapped_column(String(16))
    match_status: Mapped[str] = mapped_column(String(24))
    # Header-level issues (charges, stated total); line issues live on the lines.
    match_issues: Mapped[list[dict[str, Any]]] = mapped_column(JSONB, default=list)
    matched_at: Mapped[datetime] = mapped_column()
    subtotal_amount: Mapped[Decimal] = mapped_column()
    freight_amount: Mapped[Decimal] = mapped_column(default=Decimal(0))
    other_charges_amount: Mapped[Decimal] = mapped_column(default=Decimal(0))
    tax_amount: Mapped[Decimal] = mapped_column(default=Decimal(0))
    total_amount: Mapped[Decimal] = mapped_column()
    # The total printed on the supplier's bill, when typed in (checked against ours).
    stated_total_amount: Mapped[Decimal | None] = mapped_column(default=None)
    # Settled by outgoing payments (money-gaps); outstanding = total - settled.
    settled_amount: Mapped[Decimal] = mapped_column(default=Decimal(0))
    outstanding_amount: Mapped[Decimal] = mapped_column()
    status_reason: Mapped[str | None] = mapped_column(String(500), default=None)
    approved_at: Mapped[datetime | None] = mapped_column(default=None)
    approved_by: Mapped[uuid.UUID | None] = mapped_column(default=None)
    # Why a bill with a mismatch was approved anyway.
    approval_note: Mapped[str | None] = mapped_column(String(500), default=None)
    notes: Mapped[str | None] = mapped_column(Text, default=None)


class VendorBillLine(UUIDPrimaryKeyMixin, TenantMixin, TimestampMixin, Base):
    __tablename__ = "vendor_bill_lines"
    __table_args__ = (
        UniqueConstraint("vendor_bill_id", "line_no", name="uq_vendor_bill_lines_line_no"),
        CheckConstraint("line_no >= 1", name="line_no_positive"),
        CheckConstraint("quantity > 0", name="quantity_positive"),
        CheckConstraint("unit_price >= 0 AND line_amount >= 0", name="amounts_non_negative"),
        CheckConstraint("po_quantity IS NULL OR po_quantity > 0", name="po_quantity_positive"),
        enum_check("match_status", MatchStatus),
        enum_check("cost_category", CostCategory, nullable=True),
        # A goods line is on a purchase-order line, a service line has a cost category (ADR 0370).
        CheckConstraint(
            "(purchase_order_line_id IS NULL) = (cost_category IS NOT NULL)", name="line_kind"
        ),
        CheckConstraint(
            "purchase_order_line_id IS NULL OR product_id IS NOT NULL",
            name="goods_line_has_product",
        ),
        CheckConstraint(
            "(cost_category IS NOT NULL) = (match_status = 'not_applicable')",
            name="service_line_match",
        ),
        CheckConstraint("tax_amount >= 0", name="tax_non_negative"),
        # Goods bills carry their tax on the header.
        CheckConstraint("cost_category IS NOT NULL OR tax_amount = 0", name="goods_line_no_tax"),
    )

    vendor_bill_id: Mapped[uuid.UUID] = mapped_column(
        ForeignKey("vendor_bills.id", ondelete="CASCADE"), index=True
    )
    line_no: Mapped[int] = mapped_column()
    # Goods lines only (NULL on a service line).
    purchase_order_line_id: Mapped[uuid.UUID | None] = mapped_column(
        ForeignKey("purchase_order_lines.id", ondelete="RESTRICT"), index=True
    )
    product_id: Mapped[uuid.UUID | None] = mapped_column(
        ForeignKey("products.id", ondelete="RESTRICT"), index=True
    )
    # Service lines only (NULL on a goods line).
    cost_category: Mapped[str | None] = mapped_column(String(24), default=None)
    # A service line's tax (never allocated); 0 on goods lines.
    tax_amount: Mapped[Decimal] = mapped_column(default=Decimal(0), server_default=text("0"))
    description: Mapped[str] = mapped_column(String(1000))
    quantity: Mapped[Decimal] = mapped_column()
    unit: Mapped[str] = mapped_column(String(8))
    unit_price: Mapped[Decimal] = mapped_column()
    line_amount: Mapped[Decimal] = mapped_column()
    # The billed quantity in the PO line's unit (NULL: the units don't convert).
    po_quantity: Mapped[Decimal | None] = mapped_column(default=None)
    expected_amount: Mapped[Decimal | None] = mapped_column(default=None)
    match_status: Mapped[str] = mapped_column(String(24))
    match_issues: Mapped[list[dict[str, Any]]] = mapped_column(JSONB, default=list)


class VendorBillAllocation(
    UUIDPrimaryKeyMixin, TenantMixin, TimestampMixin, AuditMixin, ArchiveMixin, Base
):
    """Part of a service-bill line's amount charged to one shipment or one sales order, in the
    bill's currency (ADR 0370). Replaced allocations are archived, never deleted."""

    __tablename__ = "vendor_bill_allocations"
    __table_args__ = (
        enum_check("subject_type", BillAllocationSubject),
        CheckConstraint(
            "(subject_type = 'shipment' AND shipment_id IS NOT NULL AND sales_order_id IS NULL)"
            " OR (subject_type = 'sales_order' AND sales_order_id IS NOT NULL"
            " AND shipment_id IS NULL)",
            name="one_subject",
        ),
        CheckConstraint("amount > 0", name="amount_positive"),
    )

    vendor_bill_id: Mapped[uuid.UUID] = mapped_column(
        ForeignKey("vendor_bills.id", ondelete="CASCADE"), index=True
    )
    vendor_bill_line_id: Mapped[uuid.UUID] = mapped_column(
        ForeignKey("vendor_bill_lines.id", ondelete="CASCADE"), index=True
    )
    subject_type: Mapped[str] = mapped_column(String(16))
    shipment_id: Mapped[uuid.UUID | None] = mapped_column(
        ForeignKey("shipments.id", ondelete="RESTRICT"), index=True, default=None
    )
    sales_order_id: Mapped[uuid.UUID | None] = mapped_column(
        ForeignKey("sales_orders.id", ondelete="RESTRICT"), index=True, default=None
    )
    amount: Mapped[Decimal] = mapped_column()
    note: Mapped[str | None] = mapped_column(String(500), default=None)


class PurchasingSettings(
    UUIDPrimaryKeyMixin, TenantMixin, TimestampMixin, AuditMixin, VersionMixin, Base
):
    """Matching tolerances, the over-receipt allowance and expiry alerts (one row per workspace,
    created on first use)."""

    __tablename__ = "purchasing_settings"
    __table_args__ = (
        Index("uq_purchasing_settings_tenant", "tenant_id", unique=True),
        # #196: unchanged in the database; `none` is for service bills only (ADR 0370).
        CheckConstraint(
            "default_match_type IN ('two_way', 'three_way')", name="default_match_type_valid"
        ),
        CheckConstraint(
            "quantity_tolerance_pct >= 0 AND quantity_tolerance_pct <= 100"
            " AND price_tolerance_pct >= 0 AND price_tolerance_pct <= 100"
            " AND amount_tolerance_pct >= 0 AND amount_tolerance_pct <= 100"
            " AND over_receipt_pct >= 0 AND over_receipt_pct <= 100",
            name="percent_ranges",
        ),
        CheckConstraint(
            "expiry_alert_days >= 0 AND expiry_alert_days <= 365", name="alert_days_range"
        ),
    )

    quantity_tolerance_pct: Mapped[Decimal] = mapped_column(default=Decimal(0))
    price_tolerance_pct: Mapped[Decimal] = mapped_column(default=Decimal(0))
    amount_tolerance_pct: Mapped[Decimal] = mapped_column(default=Decimal(0))
    over_receipt_pct: Mapped[Decimal] = mapped_column(default=Decimal(0))
    default_match_type: Mapped[str] = mapped_column(String(16), default=MatchType.THREE_WAY)
    expiry_alert_days: Mapped[int] = mapped_column(default=30)
