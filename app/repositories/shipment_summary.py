"""Read-only aggregates for the shipment summary (SHP-03, SHP-03a): the shipment's invoices per
currency, and the money and post-shipment dates that are next. Tenant-scoped through RLS."""

from __future__ import annotations

import builtins
import uuid
from dataclasses import dataclass
from datetime import date
from decimal import Decimal

from sqlalchemy import func, select
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.payment_constants import OPEN_INVOICE_STATUSES, InvoiceStatus, RealisationStatus
from app.models.payments import Invoice, RealisationRecord


@dataclass(frozen=True)
class InvoiceTotals:
    currency: str
    count: int
    total: Decimal
    settled: Decimal
    outstanding: Decimal


@dataclass(frozen=True)
class DueItem:
    ref: str | None
    due: date


class ShipmentSummaryRepository:
    def __init__(self, db: AsyncSession) -> None:
        self.db = db

    async def invoice_totals(self, shipment_id: uuid.UUID) -> builtins.list[InvoiceTotals]:
        """Issued invoices of the shipment (not drafts, not cancelled, ADR 0102), one row per
        currency."""
        stmt = (
            select(
                Invoice.currency,
                func.count(Invoice.id),
                func.sum(Invoice.total_amount),
                func.sum(Invoice.settled_amount),
                func.sum(Invoice.outstanding_amount),
            )
            .where(
                Invoice.shipment_id == shipment_id,
                Invoice.status.not_in([InvoiceStatus.CANCELLED.value, InvoiceStatus.DRAFT.value]),
            )
            .group_by(Invoice.currency)
            .order_by(Invoice.currency)
        )
        return [
            InvoiceTotals(
                r[0], int(r[1]), r[2] or Decimal(0), r[3] or Decimal(0), r[4] or Decimal(0)
            )
            for r in (await self.db.execute(stmt)).all()
        ]

    async def open_invoices_due(
        self, shipment_id: uuid.UUID, *, limit: int = 10
    ) -> builtins.list[DueItem]:
        stmt = (
            select(Invoice.ref, Invoice.due_date)
            .where(
                Invoice.shipment_id == shipment_id,
                Invoice.status.in_([s.value for s in OPEN_INVOICE_STATUSES]),
            )
            .order_by(Invoice.due_date, Invoice.id)
            .limit(limit)
        )
        return [DueItem(r[0], r[1]) for r in (await self.db.execute(stmt)).all()]

    async def realisations_due(
        self, shipment_id: uuid.UUID, *, limit: int = 10
    ) -> builtins.list[DueItem]:
        stmt = (
            select(RealisationRecord.declaration_ref, RealisationRecord.deadline)
            .where(
                RealisationRecord.shipment_id == shipment_id,
                RealisationRecord.status != RealisationStatus.COMPLETE.value,
                RealisationRecord.deadline.is_not(None),
            )
            .order_by(RealisationRecord.deadline, RealisationRecord.id)
            .limit(limit)
        )
        return [
            DueItem(r[0], r[1]) for r in (await self.db.execute(stmt)).all() if r[1] is not None
        ]
