"""Commercial module: requirement (RFQ) -> quotation -> sales order / proforma invoice -> purchase
order (BUILD_PROMPT §1.2, §4; schema_v0 §5, generalised per ADR 0003).

Money columns are NUMERIC(18,4) in the header currency (one currency per document, ADR 0023).
Totals are stored as computed by `app/services/pricing.py` on every write, so lists and boards can
sum them in SQL. Lines have no currency of their own.
"""

from __future__ import annotations

import uuid
from datetime import date, datetime
from decimal import Decimal
from typing import Any

from sqlalchemy import (
    CheckConstraint,
    Date,
    ForeignKey,
    Index,
    Numeric,
    String,
    Text,
    UniqueConstraint,
    text,
)
from sqlalchemy.dialects.postgresql import ARRAY, JSONB
from sqlalchemy.orm import Mapped, mapped_column

from app.core.buying_constants import DutySource
from app.core.constants import TradeDirection, TradeFlow
from app.core.order_constants import (
    CostSource,
    IncotermCode,
    PaymentMethod,
    PriceSource,
    PricingStatus,
    PurchaseOrderStatus,
    QuotationStatus,
    RequirementSource,
    RequirementStatus,
    SalesOrderStatus,
)
from app.core.rules_constants import TransportMode
from app.core.sales_constants import MarginApprovalStatus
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
from app.validators.iso import minor_units


def _positive(column: str) -> CheckConstraint:
    return CheckConstraint(f"{column} > 0", name=f"{column}_positive")


def _non_negative(column: str) -> CheckConstraint:
    return CheckConstraint(f"{column} IS NULL OR {column} >= 0", name=f"{column}_non_negative")


def _percent(column: str) -> CheckConstraint:
    return CheckConstraint(
        f"{column} IS NULL OR ({column} >= 0 AND {column} <= 100)", name=f"{column}_range"
    )


class _Header(
    UUIDPrimaryKeyMixin, TenantMixin, TimestampMixin, AuditMixin, VersionMixin, ArchiveMixin
):
    """Columns every commercial document shares. A draft is archived, never deleted; anything
    further along is cancelled through its transitions (ADR 0089)."""

    ref: Mapped[str] = mapped_column(String(64))
    status: Mapped[str] = mapped_column(String(24))
    trade_direction: Mapped[str] = mapped_column(String(8), default=TradeDirection.EXPORT)
    incoterm: Mapped[str | None] = mapped_column(String(3), default=None)
    incoterm_place: Mapped[str | None] = mapped_column(String(200), default=None)
    payment_terms: Mapped[str | None] = mapped_column(String(500), default=None)
    notes: Mapped[str | None] = mapped_column(Text, default=None)


class _PricedHeader(_Header):
    currency: Mapped[str] = mapped_column(String(3))
    freight_amount: Mapped[Decimal | None] = mapped_column(default=None)
    insurance_amount: Mapped[Decimal | None] = mapped_column(default=None)
    insurance_rate_pct: Mapped[Decimal | None] = mapped_column(default=None)
    insurance_cover_pct: Mapped[Decimal] = mapped_column(default=Decimal(110))
    discount_pct: Mapped[Decimal | None] = mapped_column(default=None)
    discount_amount: Mapped[Decimal | None] = mapped_column(default=None)
    # Computed by pricing; NULL while pricing_status is incomplete.
    pricing_status: Mapped[str] = mapped_column(String(16), default=PricingStatus.INCOMPLETE)
    pricing_missing: Mapped[list[str]] = mapped_column(ARRAY(String(32)), default=list)
    subtotal_amount: Mapped[Decimal | None] = mapped_column(default=None)
    discount_total: Mapped[Decimal | None] = mapped_column(default=None)
    goods_amount: Mapped[Decimal | None] = mapped_column(default=None)
    insurance_total: Mapped[Decimal | None] = mapped_column(default=None)
    total_amount: Mapped[Decimal | None] = mapped_column(default=None)
    cost_total: Mapped[Decimal | None] = mapped_column(default=None)
    margin_amount: Mapped[Decimal | None] = mapped_column(default=None)
    margin_pct: Mapped[Decimal | None] = mapped_column(default=None)

    @property
    def minor_units(self) -> int:
        """ISO 4217 digits for display (JPY 0, USD 2, KWD 3). Currencies are validated on write."""
        digits = minor_units(self.currency)
        return 2 if digits is None else digits


def _priced_checks(table: str) -> tuple[CheckConstraint | Index, ...]:
    return (
        enum_check("trade_direction", TradeDirection),
        enum_check("incoterm", IncotermCode, nullable=True),
        enum_check("pricing_status", PricingStatus),
        CheckConstraint("currency ~ '^[A-Z]{3}$'", name="currency_format"),
        _non_negative("freight_amount"),
        _non_negative("insurance_amount"),
        _percent("insurance_rate_pct"),
        CheckConstraint(
            "insurance_cover_pct >= 100 AND insurance_cover_pct <= 200", name="cover_range"
        ),
        _percent("discount_pct"),
        _non_negative("discount_amount"),
        CheckConstraint(
            "discount_pct IS NULL OR discount_amount IS NULL", name="one_discount_kind"
        ),
        CheckConstraint(
            "insurance_amount IS NULL OR insurance_rate_pct IS NULL", name="one_insurance_kind"
        ),
        CheckConstraint(
            "(pricing_status = 'complete') = (total_amount IS NOT NULL)", name="totals_when_priced"
        ),
        Index(f"ix_{table}_board", "tenant_id", "status", "created_at"),
        # Cross-record search and lookup by number (ADR 0075).
        Index(
            f"ix_{table}_ref_trgm",
            "ref",
            postgresql_using="gin",
            postgresql_ops={"ref": "gin_trgm_ops"},
        ),
    )


class _Line(UUIDPrimaryKeyMixin, TenantMixin, TimestampMixin):
    line_no: Mapped[int] = mapped_column()
    product_id: Mapped[uuid.UUID | None] = mapped_column(
        ForeignKey("products.id", ondelete="RESTRICT"), default=None, index=True
    )
    description: Mapped[str] = mapped_column(String(1000))
    quantity: Mapped[Decimal] = mapped_column()
    # UN/ECE Rec 20 unit code (KGM, MTK, C62...).
    unit: Mapped[str] = mapped_column(String(8))
    packing: Mapped[str | None] = mapped_column(String(200), default=None)


def _line_checks() -> tuple[CheckConstraint, ...]:
    return (
        CheckConstraint("line_no >= 1", name="line_no_positive"),
        _positive("quantity"),
    )


class _PricedLine(_Line):
    unit_price: Mapped[Decimal | None] = mapped_column(default=None)
    discount_pct: Mapped[Decimal] = mapped_column(default=Decimal(0))
    # Rounded to the currency's minor unit by pricing; NULL until the line has a price.
    line_amount: Mapped[Decimal | None] = mapped_column(default=None)
    line_discount: Mapped[Decimal | None] = mapped_column(default=None)
    line_total: Mapped[Decimal | None] = mapped_column(default=None)
    # Supplier side, shown only to roles that may see costs (ADR 0025).
    unit_cost: Mapped[Decimal | None] = mapped_column(default=None)
    cost_source: Mapped[str | None] = mapped_column(String(24), default=None)
    cost_source_ref: Mapped[str | None] = mapped_column(String(120), default=None)
    supplier_id: Mapped[uuid.UUID | None] = mapped_column(
        ForeignKey("parties.id", ondelete="RESTRICT"), default=None
    )


def _priced_line_checks() -> tuple[CheckConstraint, ...]:
    return (
        *_line_checks(),
        _non_negative("unit_price"),
        _non_negative("unit_cost"),
        CheckConstraint("discount_pct >= 0 AND discount_pct <= 100", name="discount_pct_range"),
        enum_check("cost_source", CostSource, nullable=True),
    )


# ---------------------------------------------------------------- requirements


class Requirement(EntityScopedMixin, _Header, Base):
    """A buyer's request for a price (RFQ), typed in or analysed from a message."""

    __tablename__ = "requirements"
    __table_args__ = (
        UniqueConstraint("tenant_id", "ref", name="uq_requirements_tenant_ref"),
        enum_check("status", RequirementStatus),
        enum_check("source_channel", RequirementSource),
        enum_check("trade_direction", TradeDirection),
        enum_check("incoterm", IncotermCode, nullable=True),
        CheckConstraint(
            "delivery_from IS NULL OR delivery_to IS NULL OR delivery_from <= delivery_to",
            name="delivery_window_order",
        ),
        CheckConstraint(
            "destination_port IS NULL OR destination_port ~ '^[A-Z]{2}[A-Z0-9]{3}$'",
            name="destination_port_format",
        ),
        Index("ix_requirements_board", "tenant_id", "status", "created_at"),
        # --- #653 enquiry owner
        Index("ix_requirements_owner", "tenant_id", "owner_user_id"),
    )

    # Nullable: a message can carry an RFQ before intake links its sender to a party.
    customer_id: Mapped[uuid.UUID | None] = mapped_column(
        ForeignKey("parties.id", ondelete="RESTRICT"), default=None, index=True
    )
    source_channel: Mapped[str] = mapped_column(String(16), default=RequirementSource.MANUAL)
    # The message it came from, through its key row (`messages` is partitioned, ADR 0040).
    source_message_id: Mapped[uuid.UUID | None] = mapped_column(
        ForeignKey("message_keys.message_id", ondelete="SET NULL"), default=None, index=True
    )
    received_at: Mapped[datetime] = mapped_column()
    delivery_from: Mapped[date | None] = mapped_column(Date, default=None)
    delivery_to: Mapped[date | None] = mapped_column(Date, default=None)
    documents_requested: Mapped[list[str]] = mapped_column(ARRAY(String(200)), default=list)
    destination_country: Mapped[str | None] = mapped_column(String(2), default=None)
    destination_port: Mapped[str | None] = mapped_column(String(5), default=None)
    currency: Mapped[str | None] = mapped_column(String(3), default=None)
    # {field: {status, confidence, evidence[]}}: placeholders the AI analysis fills (M8 graph).
    analysis: Mapped[dict[str, Any]] = mapped_column(JSONB, default=dict)
    # --- #316 leads: the lead source it came from, what the lead said (untrusted, shown as "not
    # verified"; never matched to a party) and how many times the same lead arrived again.
    lead_source_id: Mapped[uuid.UUID | None] = mapped_column(
        ForeignKey("lead_sources.id", ondelete="RESTRICT"), default=None, index=True
    )
    lead: Mapped[dict[str, Any] | None] = mapped_column(JSONB, default=None)
    lead_duplicates: Mapped[int] = mapped_column(default=0, server_default=text("0"))
    # --- #653 enquiry owner: the member who handles it (NULL: unassigned).
    owner_user_id: Mapped[uuid.UUID | None] = mapped_column(
        ForeignKey("users.id", ondelete="SET NULL"), default=None
    )


class RequirementLine(_Line, Base):
    __tablename__ = "requirement_lines"
    __table_args__ = (
        UniqueConstraint("requirement_id", "line_no", name="uq_requirement_lines_line_no"),
        CheckConstraint("line_no >= 1", name="line_no_positive"),
        CheckConstraint("quantity IS NULL OR quantity > 0", name="quantity_positive"),
        CheckConstraint("(quantity IS NULL) = (unit IS NULL)", name="quantity_has_unit"),
        _non_negative("target_price"),
    )

    requirement_id: Mapped[uuid.UUID] = mapped_column(
        ForeignKey("requirements.id", ondelete="CASCADE"), index=True
    )
    # The buyer's wording ("Acetone 99.5% min, ISO tank").
    description: Mapped[str] = mapped_column(String(1000))
    grade: Mapped[str | None] = mapped_column(String(200), default=None)
    specs: Mapped[str | None] = mapped_column(Text, default=None)
    # "Not stated" is allowed: quantity and unit stay NULL together.
    quantity: Mapped[Decimal | None] = mapped_column(default=None)  # type: ignore[assignment]
    unit: Mapped[str | None] = mapped_column(String(8), default=None)  # type: ignore[assignment]
    target_price: Mapped[Decimal | None] = mapped_column(default=None)
    analysis: Mapped[dict[str, Any]] = mapped_column(JSONB, default=dict)


# ---------------------------------------------------------------- quotations


class Quotation(EntityScopedMixin, _PricedHeader, Base):
    """A priced offer. Revisions share `ref` and count up `revision`; the old one is superseded."""

    __tablename__ = "quotations"
    __table_args__ = (
        UniqueConstraint("tenant_id", "ref", "revision", name="uq_quotations_tenant_ref_revision"),
        enum_check("status", QuotationStatus),
        enum_check("margin_approval_status", MarginApprovalStatus, nullable=True),
        CheckConstraint("revision >= 1", name="revision_positive"),
        CheckConstraint(
            "(margin_approval_status IS NULL) = (margin_approval_at IS NULL)",
            name="margin_approval_has_time",
        ),
        CheckConstraint(
            "margin_approval_status IS DISTINCT FROM 'approved' OR margin_approval_pct IS NOT NULL",
            name="margin_approval_has_pct",
        ),
        *_priced_checks("quotations"),
        # One quotation per approved Purser draft (#632): the outbox handler is idempotent.
        Index(
            "uq_quotations_source_approval",
            "tenant_id",
            "source_approval_id",
            unique=True,
            postgresql_where=text("source_approval_id IS NOT NULL"),
        ),
    )

    revision: Mapped[int] = mapped_column(default=1)
    requirement_id: Mapped[uuid.UUID | None] = mapped_column(
        ForeignKey("requirements.id", ondelete="RESTRICT"), default=None, index=True
    )
    customer_id: Mapped[uuid.UUID] = mapped_column(
        ForeignKey("parties.id", ondelete="RESTRICT"), index=True
    )
    supersedes_id: Mapped[uuid.UUID | None] = mapped_column(
        ForeignKey("quotations.id", ondelete="RESTRICT"), default=None
    )
    valid_until: Mapped[date | None] = mapped_column(Date, default=None)
    sent_at: Mapped[datetime | None] = mapped_column(default=None)
    decided_at: Mapped[datetime | None] = mapped_column(default=None)
    decision_reason: Mapped[str | None] = mapped_column(String(500), default=None)
    # Structured payment term from the catalogue (ADR 0078): the id and a snapshot taken when it
    # was set, so later catalogue edits never change this document's terms.
    payment_term_id: Mapped[uuid.UUID | None] = mapped_column(
        ForeignKey("payment_terms.id", ondelete="SET NULL"), default=None
    )
    payment_term_snapshot: Mapped[dict[str, Any] | None] = mapped_column(JSONB, default=None)
    # Why this revision was made (QUO-05); NULL on the first revision.
    revision_reason: Mapped[str | None] = mapped_column(String(500), default=None)
    # Sign-off for a margin below the workspace floor (QUO-07, ADR 0087): requested by whoever
    # prepared it, approved or rejected by an approver within their limit. `margin_approval_pct`
    # is the margin approved: a later edit that lowers the margin needs a new approval.
    margin_approval_status: Mapped[str | None] = mapped_column(String(16), default=None)
    margin_approval_pct: Mapped[Decimal | None] = mapped_column(default=None)
    margin_approval_note: Mapped[str | None] = mapped_column(String(500), default=None)
    margin_approval_by: Mapped[uuid.UUID | None] = mapped_column(default=None)
    margin_approval_at: Mapped[datetime | None] = mapped_column(default=None)
    # The approval this quotation was created from (Purser's drafted quotation, #632).
    # use_alter: without it this edge closes an FK cycle (approvals, quotations, sales_orders,
    # shipments, ...) and scrambles the workspace purge's delete order (data_rights.tenant_tables).
    source_approval_id: Mapped[uuid.UUID | None] = mapped_column(
        ForeignKey(
            "approvals.id",
            ondelete="SET NULL",
            use_alter=True,
            name="fk_quotations_source_approval_id_approvals",
        ),
        default=None,
    )


class QuotationLine(_PricedLine, Base):
    __tablename__ = "quotation_lines"
    __table_args__ = (
        UniqueConstraint("quotation_id", "line_no", name="uq_quotation_lines_line_no"),
        enum_check("price_source", PriceSource),
        *_priced_line_checks(),
    )

    quotation_id: Mapped[uuid.UUID] = mapped_column(
        ForeignKey("quotations.id", ondelete="CASCADE"), index=True
    )
    requirement_line_id: Mapped[uuid.UUID | None] = mapped_column(
        ForeignKey("requirement_lines.id", ondelete="SET NULL"), default=None
    )
    price_source: Mapped[str] = mapped_column(String(24), default=PriceSource.MANUAL)
    # Human reference of where the suggested price came from ("QT-26-004 r2, CIF, 2026-11-02").
    price_source_ref: Mapped[str | None] = mapped_column(String(120), default=None)


# ---------------------------------------------------------------- sales orders / proforma


class SalesOrder(EntityScopedMixin, _PricedHeader, Base):
    """A confirmed (or about to be confirmed) order; carries the proforma invoice number."""

    __tablename__ = "sales_orders"
    __table_args__ = (
        UniqueConstraint("tenant_id", "ref", name="uq_sales_orders_tenant_ref"),
        Index(
            "uq_sales_orders_tenant_pi_number",
            "tenant_id",
            "pi_number",
            unique=True,
            postgresql_where=text("pi_number IS NOT NULL"),
        ),
        enum_check("status", SalesOrderStatus),
        enum_check("payment_method", PaymentMethod, nullable=True),
        _percent("advance_pct"),
        _non_negative("advance_amount"),
        *_priced_checks("sales_orders"),
        enum_check("trade_flow", TradeFlow),  # --- #38 trade flow
    )

    quotation_id: Mapped[uuid.UUID | None] = mapped_column(
        ForeignKey("quotations.id", ondelete="RESTRICT"), default=None, index=True
    )
    requirement_id: Mapped[uuid.UUID | None] = mapped_column(
        ForeignKey("requirements.id", ondelete="RESTRICT"), default=None
    )
    customer_id: Mapped[uuid.UUID] = mapped_column(
        ForeignKey("parties.id", ondelete="RESTRICT"), index=True
    )
    # --- #38 trade flow: next to `trade_direction` (ADR 0301); existing rows are `direct`.
    trade_flow: Mapped[str] = mapped_column(
        String(16), default=TradeFlow.DIRECT, server_default=text("'direct'")
    )
    customer_po_number: Mapped[str | None] = mapped_column(String(100), default=None)
    customer_po_date: Mapped[date | None] = mapped_column(Date, default=None)
    pi_number: Mapped[str | None] = mapped_column(String(64), default=None)
    pi_date: Mapped[date | None] = mapped_column(Date, default=None)
    payment_method: Mapped[str | None] = mapped_column(String(16), default=None)
    advance_pct: Mapped[Decimal | None] = mapped_column(default=None)
    advance_amount: Mapped[Decimal | None] = mapped_column(default=None)
    latest_ship_date: Mapped[date | None] = mapped_column(Date, default=None)
    partial_shipment_allowed: Mapped[bool | None] = mapped_column(default=None)
    transhipment_allowed: Mapped[bool | None] = mapped_column(default=None)
    confirmed_at: Mapped[datetime | None] = mapped_column(default=None)
    status_reason: Mapped[str | None] = mapped_column(String(500), default=None)
    # Structured payment term from the catalogue (ADR 0078): the id and a snapshot taken when it
    # was set, so later catalogue edits never change this document's terms.
    payment_term_id: Mapped[uuid.UUID | None] = mapped_column(
        ForeignKey("payment_terms.id", ondelete="SET NULL"), default=None
    )
    payment_term_snapshot: Mapped[dict[str, Any] | None] = mapped_column(JSONB, default=None)
    # Amendments after the order was drafted (SO-04, ADR 0088): 0 = as first agreed.
    amendment_no: Mapped[int] = mapped_column(default=0, server_default=text("0"))
    # Where the goods leave from and which branch bills them (ADR 0130 §6).
    ship_from_location_id: Mapped[uuid.UUID | None] = mapped_column(
        ForeignKey("locations.id", ondelete="RESTRICT"), default=None
    )
    bill_from_location_id: Mapped[uuid.UUID | None] = mapped_column(
        ForeignKey("locations.id", ondelete="RESTRICT"), default=None
    )
    # --- #255 commissions: the sales representative who brought the order and the commission
    # agreement that applies (ADR 0411).
    agent_id: Mapped[uuid.UUID | None] = mapped_column(
        ForeignKey("parties.id", ondelete="RESTRICT"), default=None, index=True
    )
    commission_agreement_id: Mapped[uuid.UUID | None] = mapped_column(
        ForeignKey("commission_agreements.id", ondelete="RESTRICT"), default=None, index=True
    )
    # --- #299 salesperson: the member credited with the sale; defaulted from the buyer on
    # create, editable while the order is open (ADR 0394, Sales section).
    salesperson_user_id: Mapped[uuid.UUID | None] = mapped_column(
        ForeignKey("users.id", ondelete="SET NULL"), default=None, index=True
    )
    # --- end #299


class SalesOrderLine(_PricedLine, Base):
    __tablename__ = "sales_order_lines"
    __table_args__ = (
        UniqueConstraint("sales_order_id", "line_no", name="uq_sales_order_lines_line_no"),
        *_priced_line_checks(),
        CheckConstraint(
            "cancelled_qty >= 0 AND cancelled_qty <= quantity", name="cancelled_qty_range"
        ),
        CheckConstraint(
            "opening_shipped_qty >= 0 AND cancelled_qty + opening_shipped_qty <= quantity",
            name="opening_shipped_qty_range",
        ),
        _percent("tax_rate_pct"),  # --- #640 line tax rate (ADR 0745)
    )

    sales_order_id: Mapped[uuid.UUID] = mapped_column(
        ForeignKey("sales_orders.id", ondelete="CASCADE"), index=True
    )
    quotation_line_id: Mapped[uuid.UUID | None] = mapped_column(
        ForeignKey("quotation_lines.id", ondelete="SET NULL"), default=None
    )
    # Cancelled or short-closed in the line's unit (SO-05, ADR 0088); the priced quantity stays.
    cancelled_qty: Mapped[Decimal] = mapped_column(default=Decimal(0), server_default=text("0"))
    # Shipped before the workspace started, on shipments that aren't in EximFlow (an imported
    # open order, ADR 0114). Counts as shipped in fulfilment; set only by the import.
    opening_shipped_qty: Mapped[Decimal] = mapped_column(
        default=Decimal(0), server_default=text("0")
    )
    # Documents (PI, CI, PL) are generated from catalogued products.
    product_id: Mapped[uuid.UUID] = mapped_column(
        ForeignKey("products.id", ondelete="RESTRICT"), index=True
    )
    # --- #640 line tax rate (ADR 0745): the seller-country indirect-tax rate for the goods, in
    # percent, whether or not tax is charged. NULL = not stated; 0 = zero-rated or exempt.
    tax_rate_pct: Mapped[Decimal | None] = mapped_column(Numeric(7, 4), default=None)


# ---------------------------------------------------------------- purchase orders


class PurchaseOrder(EntityScopedMixin, _PricedHeader, Base):
    """An order to a supplier, usually back-to-back with a sales order. An import purchase order
    (`trade_direction = import`) also carries where the goods come from and go to, and a manual
    expected-duty placeholder that import-core replaces from the declaration (ADR 0139)."""

    __tablename__ = "purchase_orders"
    __table_args__ = (
        UniqueConstraint("tenant_id", "ref", name="uq_purchase_orders_tenant_ref"),
        enum_check("status", PurchaseOrderStatus),
        enum_check("transport_mode", TransportMode, nullable=True),
        enum_check("expected_duty_source", DutySource, nullable=True),
        CheckConstraint(
            "origin_country IS NULL OR origin_country ~ '^[A-Z]{2}$'", name="origin_format"
        ),
        CheckConstraint(
            "destination_country IS NULL OR destination_country ~ '^[A-Z]{2}$'",
            name="destination_format",
        ),
        CheckConstraint(
            "port_of_loading IS NULL OR port_of_loading ~ '^[A-Z]{2}[A-Z0-9]{3}$'",
            name="port_of_loading_format",
        ),
        CheckConstraint(
            "port_of_discharge IS NULL OR port_of_discharge ~ '^[A-Z]{2}[A-Z0-9]{3}$'",
            name="port_of_discharge_format",
        ),
        CheckConstraint(
            "(expected_duty_amount IS NULL) = (expected_duty_currency IS NULL)"
            " AND (expected_duty_amount IS NULL) = (expected_duty_source IS NULL)",
            name="expected_duty_complete",
        ),
        _non_negative("expected_duty_amount"),
        CheckConstraint(
            "expected_duty_currency IS NULL OR expected_duty_currency ~ '^[A-Z]{3}$'",
            name="expected_duty_currency_format",
        ),
        *_priced_checks("purchase_orders"),
        enum_check("trade_flow", TradeFlow),  # --- #38 trade flow
    )

    supplier_id: Mapped[uuid.UUID] = mapped_column(
        ForeignKey("parties.id", ondelete="RESTRICT"), index=True
    )
    sales_order_id: Mapped[uuid.UUID | None] = mapped_column(
        ForeignKey("sales_orders.id", ondelete="RESTRICT"), default=None, index=True
    )
    order_date: Mapped[date] = mapped_column(Date)
    # --- #38 trade flow: next to `trade_direction` (ADR 0301); existing rows are `direct`.
    trade_flow: Mapped[str] = mapped_column(
        String(16), default=TradeFlow.DIRECT, server_default=text("'direct'")
    )
    cargo_ready_date: Mapped[date | None] = mapped_column(Date, default=None)
    # The date the supplier confirmed the order (PO-04).
    acknowledged_on: Mapped[date | None] = mapped_column(Date, default=None)
    # Our warehouse or plant the supplier delivers to (ADR 0130 §6).
    ship_to_location_id: Mapped[uuid.UUID | None] = mapped_column(
        ForeignKey("locations.id", ondelete="RESTRICT"), default=None
    )
    status_reason: Mapped[str | None] = mapped_column(String(500), default=None)
    # Import purchase orders (ADR 0139): where the goods come from and go to.
    origin_country: Mapped[str | None] = mapped_column(String(2), default=None)
    destination_country: Mapped[str | None] = mapped_column(String(2), default=None)
    port_of_loading: Mapped[str | None] = mapped_column(String(5), default=None)
    port_of_discharge: Mapped[str | None] = mapped_column(String(5), default=None)
    transport_mode: Mapped[str | None] = mapped_column(String(16), default=None)
    # Expected duty: typed by a person (manual) or from the import declaration (import-core).
    expected_duty_amount: Mapped[Decimal | None] = mapped_column(default=None)
    expected_duty_currency: Mapped[str | None] = mapped_column(String(3), default=None)
    expected_duty_source: Mapped[str | None] = mapped_column(String(16), default=None)
    expected_duty_note: Mapped[str | None] = mapped_column(String(500), default=None)


class PurchaseOrderLine(_Line, Base):
    __tablename__ = "purchase_order_lines"
    __table_args__ = (
        UniqueConstraint("purchase_order_id", "line_no", name="uq_purchase_order_lines_line_no"),
        *_line_checks(),
        _non_negative("unit_price"),
        CheckConstraint("discount_pct >= 0 AND discount_pct <= 100", name="discount_pct_range"),
        CheckConstraint(
            "accepted_qty >= 0 AND rejected_qty >= 0 AND received_qty = accepted_qty + rejected_qty",
            name="received_adds_up",
        ),
    )

    purchase_order_id: Mapped[uuid.UUID] = mapped_column(
        ForeignKey("purchase_orders.id", ondelete="CASCADE"), index=True
    )
    sales_order_line_id: Mapped[uuid.UUID | None] = mapped_column(
        ForeignKey("sales_order_lines.id", ondelete="SET NULL"), default=None, index=True
    )
    product_id: Mapped[uuid.UUID] = mapped_column(
        ForeignKey("products.id", ondelete="RESTRICT"), index=True
    )
    # The supplier's price: a cost to us.
    unit_price: Mapped[Decimal | None] = mapped_column(default=None)
    discount_pct: Mapped[Decimal] = mapped_column(default=Decimal(0))
    line_amount: Mapped[Decimal | None] = mapped_column(default=None)
    line_discount: Mapped[Decimal | None] = mapped_column(default=None)
    line_total: Mapped[Decimal | None] = mapped_column(default=None)
    # Goods receipts (ADR 0139), in this line's unit.
    received_qty: Mapped[Decimal] = mapped_column(default=Decimal(0), server_default=text("0"))
    accepted_qty: Mapped[Decimal] = mapped_column(default=Decimal(0), server_default=text("0"))
    rejected_qty: Mapped[Decimal] = mapped_column(default=Decimal(0), server_default=text("0"))
