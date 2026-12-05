"""Job work and subcontracting (BM-74, ADR 0414): material sent to a job worker for processing,
what came back, and how each return settles the material sent. All tables are tenant data under
forced RLS (migration 0530).

- `job_work_orders`: the order (entity-scoped, ADR 0130: the `set_entity_id` trigger takes the
  entity from the linked sales order, else the caller's or the default entity).
- `job_work_issues`: material sent out, from a lot (a stock movement `issue_job_work`) or not, with
  the outward challan number and, when the pack sets a return period, the date it is due back.
  The lot's cost is copied at issue time, so later edits to the lot don't move the output's cost.
- `job_work_receipts` + `job_work_receipt_lines`: what came back (output, scrap, returned
  material). Lines that create stock name their lot (`LotSource.job_work`).
- `job_work_consumptions`: which issue each receipt line settles, how much and with what loss,
  also in the issue's unit so an issue's open balance is a plain subtraction.
- `job_work_order_bills`: the job worker's service bills linked to the order.

Quantities are NUMERIC(18,4) with their unit; money NUMERIC(18,4) with its currency.
"""

from __future__ import annotations

import uuid
from datetime import date
from decimal import Decimal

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
from sqlalchemy.orm import Mapped, mapped_column

from app.core.order_constants import (
    JobWorkChargeBasis,
    JobWorkGoodsClass,
    JobWorkLineKind,
    JobWorkStatus,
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


class JobWorkOrder(
    UUIDPrimaryKeyMixin,
    TenantMixin,
    TimestampMixin,
    AuditMixin,
    ArchiveMixin,
    VersionMixin,
    EntityScopedMixin,
    Base,
):
    __tablename__ = "job_work_orders"
    __table_args__ = (
        Index("uq_job_work_orders_tenant_ref", "tenant_id", "ref", unique=True),
        enum_check("status", JobWorkStatus),
        enum_check("charge_basis", JobWorkChargeBasis, nullable=True),
        CheckConstraint("output_quantity > 0", name="output_quantity_positive"),
        CheckConstraint(
            "allowed_loss_pct >= 0 AND allowed_loss_pct <= 100", name="allowed_loss_range"
        ),
        CheckConstraint("charge_amount IS NULL OR charge_amount >= 0", name="charge_non_negative"),
        CheckConstraint(
            "(charge_amount IS NULL) = (charge_basis IS NULL)", name="charge_has_basis"
        ),
        CheckConstraint(
            "charge_amount IS NULL OR currency IS NOT NULL", name="charge_has_currency"
        ),
        CheckConstraint("currency IS NULL OR currency ~ '^[A-Z]{3}$'", name="currency_format"),
        CheckConstraint(
            "status <> 'cancelled' OR status_reason IS NOT NULL", name="cancelled_has_reason"
        ),
        Index("ix_job_work_orders_status", "tenant_id", "status", "created_at"),
        Index("ix_job_work_orders_created", "tenant_id", "created_at", "id"),
    )

    # JW-26-0001, from the `job_work` series at creation.
    ref: Mapped[str] = mapped_column(String(32))
    # A party with the `supplier` role: job work is a kind of supply.
    job_worker_id: Mapped[uuid.UUID] = mapped_column(
        ForeignKey("parties.id", ondelete="RESTRICT"), index=True
    )
    # What the job worker does (dyeing, milling, coating...).
    process: Mapped[str] = mapped_column(Text)
    sales_order_id: Mapped[uuid.UUID | None] = mapped_column(
        ForeignKey("sales_orders.id", ondelete="RESTRICT"), default=None, index=True
    )
    # What is expected back.
    output_product_id: Mapped[uuid.UUID] = mapped_column(
        ForeignKey("products.id", ondelete="RESTRICT"), index=True
    )
    output_quantity: Mapped[Decimal] = mapped_column()
    output_unit: Mapped[str] = mapped_column(String(8))
    # Process loss allowed on the material sent, in percent.
    allowed_loss_pct: Mapped[Decimal] = mapped_column(
        Numeric(9, 4), default=Decimal(0), server_default=text("0")
    )
    # The processing charge: per unit of output (in `output_unit`) or one amount.
    charge_amount: Mapped[Decimal | None] = mapped_column(default=None)
    charge_basis: Mapped[str | None] = mapped_column(String(16), default=None)
    # The order's currency: the charge's, and the output lots' cost currency.
    currency: Mapped[str | None] = mapped_column(String(3), default=None)
    due_on: Mapped[date | None] = mapped_column(Date, default=None)
    status: Mapped[str] = mapped_column(String(24), default=JobWorkStatus.DRAFT)
    # Why it was cancelled (or the note given with another move).
    status_reason: Mapped[str | None] = mapped_column(Text, default=None)


class JobWorkIssue(UUIDPrimaryKeyMixin, TenantMixin, TimestampMixin, Base):
    """Material sent to the job worker (one outward challan line)."""

    __tablename__ = "job_work_issues"
    __table_args__ = (
        enum_check("goods_class", JobWorkGoodsClass),
        CheckConstraint("quantity > 0", name="quantity_positive"),
        CheckConstraint(
            "(lot_id IS NULL) = (lot_quantity IS NULL AND lot_unit IS NULL)", name="lot_quantity"
        ),
        CheckConstraint("lot_quantity IS NULL OR lot_quantity > 0", name="lot_quantity_positive"),
        CheckConstraint("(unit_cost IS NULL) = (cost_currency IS NULL)", name="cost_has_currency"),
        CheckConstraint("unit_cost IS NULL OR lot_id IS NOT NULL", name="cost_from_lot"),
        CheckConstraint(
            "due_back_on IS NULL OR due_back_on >= issued_on", name="due_back_after_issue"
        ),
        Index("ix_job_work_issues_order", "tenant_id", "order_id", "created_at"),
    )

    order_id: Mapped[uuid.UUID] = mapped_column(
        ForeignKey("job_work_orders.id", ondelete="CASCADE"), index=True
    )
    product_id: Mapped[uuid.UUID] = mapped_column(
        ForeignKey("products.id", ondelete="RESTRICT"), index=True
    )
    lot_id: Mapped[uuid.UUID | None] = mapped_column(
        ForeignKey("lots.id", ondelete="RESTRICT"), default=None, index=True
    )
    # As entered.
    quantity: Mapped[Decimal] = mapped_column()
    unit: Mapped[str] = mapped_column(String(8))
    # What left the lot, in the lot's unit (the stock movement's quantity).
    lot_quantity: Mapped[Decimal | None] = mapped_column(default=None)
    lot_unit: Mapped[str | None] = mapped_column(String(8), default=None)
    # The lot's cost per lot unit when the material left (null: the lot had none).
    unit_cost: Mapped[Decimal | None] = mapped_column(default=None)
    cost_currency: Mapped[str | None] = mapped_column(String(3), default=None)
    stock_movement_id: Mapped[uuid.UUID | None] = mapped_column(
        ForeignKey("stock_movements.id", ondelete="RESTRICT"), default=None
    )
    goods_class: Mapped[str] = mapped_column(String(16), default=JobWorkGoodsClass.INPUT)
    issued_on: Mapped[date] = mapped_column(Date)
    # The outward challan or delivery note number.
    dispatch_ref: Mapped[str | None] = mapped_column(String(80), default=None)
    # `issued_on` + the pack's return period for the goods class (null: the pack sets none).
    due_back_on: Mapped[date | None] = mapped_column(Date, default=None)
    created_by: Mapped[uuid.UUID | None] = mapped_column(default=None)


class JobWorkReceipt(UUIDPrimaryKeyMixin, TenantMixin, TimestampMixin, Base):
    """What came back from the job worker on one day, against the job worker's return document."""

    __tablename__ = "job_work_receipts"
    __table_args__ = (Index("ix_job_work_receipts_order", "tenant_id", "order_id", "created_at"),)

    order_id: Mapped[uuid.UUID] = mapped_column(
        ForeignKey("job_work_orders.id", ondelete="CASCADE"), index=True
    )
    received_on: Mapped[date] = mapped_column(Date)
    # The job worker's return document (delivery challan, invoice) number.
    return_ref: Mapped[str | None] = mapped_column(String(80), default=None)
    return_date: Mapped[date | None] = mapped_column(Date, default=None)
    # Where the lots created by this receipt are (a masters-ext location).
    location_id: Mapped[uuid.UUID | None] = mapped_column(
        ForeignKey("locations.id", ondelete="RESTRICT"), default=None
    )
    notes: Mapped[str | None] = mapped_column(Text, default=None)
    created_by: Mapped[uuid.UUID | None] = mapped_column(default=None)


class JobWorkReceiptLine(UUIDPrimaryKeyMixin, TenantMixin, TimestampMixin, Base):
    __tablename__ = "job_work_receipt_lines"
    __table_args__ = (
        UniqueConstraint("receipt_id", "line_no", name="uq_job_work_receipt_lines_line_no"),
        enum_check("kind", JobWorkLineKind),
        CheckConstraint("line_no >= 1", name="line_no_positive"),
        CheckConstraint("quantity > 0", name="quantity_positive"),
        CheckConstraint("(unit_cost IS NULL) = (cost_currency IS NULL)", name="cost_has_currency"),
        CheckConstraint("unit_cost IS NULL OR unit_cost >= 0", name="unit_cost_non_negative"),
        Index("ix_job_work_receipt_lines_order", "tenant_id", "order_id", "kind"),
    )

    receipt_id: Mapped[uuid.UUID] = mapped_column(
        ForeignKey("job_work_receipts.id", ondelete="CASCADE"), index=True
    )
    order_id: Mapped[uuid.UUID] = mapped_column(
        ForeignKey("job_work_orders.id", ondelete="CASCADE"), index=True
    )
    line_no: Mapped[int] = mapped_column()
    kind: Mapped[str] = mapped_column(String(24))
    product_id: Mapped[uuid.UUID] = mapped_column(
        ForeignKey("products.id", ondelete="RESTRICT"), index=True
    )
    quantity: Mapped[Decimal] = mapped_column()
    unit: Mapped[str] = mapped_column(String(8))
    # The job worker's batch or lot number for what came back.
    batch_number: Mapped[str | None] = mapped_column(String(100), default=None)
    # Output lines: the quantity in the order's output unit (what completes the order).
    order_quantity: Mapped[Decimal | None] = mapped_column(default=None)
    # The lot this line created (output, returned material, stocked scrap).
    lot_id: Mapped[uuid.UUID | None] = mapped_column(
        ForeignKey("lots.id", ondelete="RESTRICT"), default=None, index=True
    )
    # The cost per unit of the line's lot (ADR 0414 §cost); null with `cost_incomplete`.
    unit_cost: Mapped[Decimal | None] = mapped_column(default=None)
    cost_currency: Mapped[str | None] = mapped_column(String(3), default=None)
    cost_incomplete: Mapped[bool] = mapped_column(default=False)


class JobWorkConsumption(UUIDPrimaryKeyMixin, TenantMixin, TimestampMixin, Base):
    """How much of one issue a receipt line settles: consumed (or returned, or scrapped) plus the
    process loss, as entered and in the issue's unit."""

    __tablename__ = "job_work_consumptions"
    __table_args__ = (
        CheckConstraint("quantity > 0", name="quantity_positive"),
        CheckConstraint("loss_quantity >= 0", name="loss_non_negative"),
        CheckConstraint("issue_quantity > 0 AND issue_loss >= 0", name="issue_quantities_positive"),
        Index("ix_job_work_consumptions_issue", "tenant_id", "issue_id"),
    )

    receipt_line_id: Mapped[uuid.UUID] = mapped_column(
        ForeignKey("job_work_receipt_lines.id", ondelete="CASCADE"), index=True
    )
    issue_id: Mapped[uuid.UUID] = mapped_column(
        ForeignKey("job_work_issues.id", ondelete="RESTRICT"), index=True
    )
    # As entered; the loss is in the same unit.
    quantity: Mapped[Decimal] = mapped_column()
    unit: Mapped[str] = mapped_column(String(8))
    loss_quantity: Mapped[Decimal] = mapped_column(default=Decimal(0))
    # The same in the issue's unit.
    issue_quantity: Mapped[Decimal] = mapped_column()
    issue_loss: Mapped[Decimal] = mapped_column(default=Decimal(0))


class JobWorkOrderBill(UUIDPrimaryKeyMixin, TenantMixin, TimestampMixin, Base):
    """A job worker's service bill linked to the order (the processing charge)."""

    __tablename__ = "job_work_order_bills"
    __table_args__ = (
        UniqueConstraint("order_id", "vendor_bill_id", name="uq_job_work_order_bills_link"),
    )

    order_id: Mapped[uuid.UUID] = mapped_column(
        ForeignKey("job_work_orders.id", ondelete="CASCADE"), index=True
    )
    vendor_bill_id: Mapped[uuid.UUID] = mapped_column(
        ForeignKey("vendor_bills.id", ondelete="RESTRICT"), index=True
    )
    created_by: Mapped[uuid.UUID | None] = mapped_column(default=None)
