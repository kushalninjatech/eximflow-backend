"""Imports, their rows, and the read-only master-data lookups intake and imports need."""

from __future__ import annotations

import builtins
import uuid
from collections.abc import AsyncIterator, Collection, Sequence
from contextlib import asynccontextmanager
from dataclasses import dataclass
from datetime import date
from decimal import Decimal

from sqlalchemy import func, select
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.payment_constants import FxRateSource, RealisationStatus
from app.models.company import PaymentTerm
from app.models.imports import Import, ImportedRecord, ImportRow
from app.models.letter_of_credit import LetterOfCredit
from app.models.numbering import NumberingSeries
from app.models.orders import SalesOrder, SalesOrderLine
from app.models.party import Contact, Party
from app.models.payments import FxRateRecord, Invoice, PaymentAllocation, RealisationRecord
from app.models.price_list import PriceList
from app.models.product import Product
from app.models.product_catalog import ProductUnit
from app.models.reference import Port, Unit
from app.models.shipment import Shipment
from app.repositories.base import BaseRepository


class ImportRepository(BaseRepository[Import]):
    model = Import

    async def list_recent(
        self, *, cursor: str | None, limit: int | None, kinds: Collection[str] | None = None
    ) -> tuple[list[Import], str | None]:
        stmt = select(Import)
        if kinds is not None:
            stmt = stmt.where(Import.kind.in_(list(kinds)))
        return await self.page(
            stmt,
            sort=[Import.created_at, Import.id],
            cursor=cursor,
            limit=limit,
            descending=True,
        )


class ImportRowRepository(BaseRepository[ImportRow]):
    model = ImportRow

    async def add_many(self, rows: Sequence[ImportRow]) -> None:
        self.db.add_all(rows)
        await self.db.flush()

    async def for_import(
        self,
        import_id: uuid.UUID,
        *,
        statuses: Collection[str] | None = None,
        before: int | None = None,
    ) -> builtins.list[ImportRow]:
        """Rows in row order; only `statuses` when given; only rows above `before`."""
        stmt = select(ImportRow).where(ImportRow.import_id == import_id)
        if statuses is not None:
            stmt = stmt.where(ImportRow.status.in_(list(statuses)))
        if before is not None:
            stmt = stmt.where(ImportRow.row_number < before)
        return list((await self.db.execute(stmt.order_by(ImportRow.row_number))).scalars())

    async def page_for_import(
        self,
        import_id: uuid.UUID,
        *,
        statuses: Collection[str] | None,
        cursor: str | None,
        limit: int | None,
    ) -> tuple[builtins.list[ImportRow], str | None]:
        stmt = select(ImportRow).where(ImportRow.import_id == import_id)
        if statuses:
            stmt = stmt.where(ImportRow.status.in_(list(statuses)))
        return await self.page(
            stmt, sort=[ImportRow.row_number, ImportRow.id], cursor=cursor, limit=limit
        )

    async def get_by_number(
        self, import_id: uuid.UUID, row_number: int, *, lock: bool = False
    ) -> ImportRow | None:
        stmt = select(ImportRow).where(
            ImportRow.import_id == import_id, ImportRow.row_number == row_number
        )
        if lock:
            stmt = stmt.with_for_update()
        return (await self.db.execute(stmt)).scalar_one_or_none()

    async def counts(self, import_id: uuid.UUID) -> dict[str, int]:
        """Rows per status."""
        stmt = (
            select(ImportRow.status, func.count())
            .where(ImportRow.import_id == import_id)
            .group_by(ImportRow.status)
        )
        return {status: count for status, count in (await self.db.execute(stmt)).all()}

    @asynccontextmanager
    async def savepoint(self) -> AsyncIterator[None]:
        """Everything inside is undone together if it raises; the request transaction lives on
        (one row of an import that a service refuses doesn't undo the others)."""
        async with self.db.begin_nested():
            yield


class MasterDataLookupRepository:
    """Read-only lookups over parties and products for dedupe and the security screen."""

    def __init__(self, db: AsyncSession) -> None:
        self.db = db

    async def party_email_domains(self) -> list[str]:
        stmt = (
            select(func.unnest(Party.email_domains)).where(Party.archived_at.is_(None)).distinct()
        )
        return [d for d in (await self.db.execute(stmt)).scalars() if d]

    async def party_for_domain(self, domain: str) -> uuid.UUID | None:
        stmt = (
            select(Party.id)
            .where(Party.archived_at.is_(None), Party.email_domains.contains([domain.lower()]))
            .order_by(Party.created_at)
            .limit(1)
        )
        return (await self.db.execute(stmt)).scalar_one_or_none()

    async def party_for_contact(self, address: str) -> uuid.UUID | None:
        """A party whose contact has this email or WhatsApp number."""
        stmt = (
            select(Contact.party_id)
            .where(
                Contact.archived_at.is_(None),
                (func.lower(Contact.email) == address.lower())
                | (Contact.whatsapp == address)
                | (Contact.phone == address),
            )
            .limit(1)
        )
        return (await self.db.execute(stmt)).scalar_one_or_none()

    async def parties_for_dedupe(self) -> list[Party]:
        stmt = select(Party).where(Party.archived_at.is_(None))
        return list((await self.db.execute(stmt)).scalars())

    async def parties_for_links(self) -> list[Party]:
        """Every party, archived ones too (a contacts import says when a name is archived)."""
        return list((await self.db.execute(select(Party))).scalars())

    async def contacts_for_dedupe(self) -> list[Contact]:
        stmt = select(Contact).where(Contact.archived_at.is_(None))
        return list((await self.db.execute(stmt)).scalars())

    async def products_for_dedupe(self) -> list[Product]:
        stmt = select(Product).where(Product.archived_at.is_(None))
        return list((await self.db.execute(stmt)).scalars())


# ---------------------------------------------------------------- open balances (ADR 0112)


@dataclass(frozen=True, slots=True)
class ProductFact:
    id: uuid.UUID
    sku: str
    name: str
    unit: str
    archived: bool


@dataclass(frozen=True, slots=True)
class OrderLineFact:
    id: uuid.UUID
    sales_order_id: uuid.UUID
    product_id: uuid.UUID
    unit: str
    quantity: Decimal


@dataclass(frozen=True, slots=True)
class OrderFact:
    id: uuid.UUID
    ref: str
    pi_number: str | None
    customer_id: uuid.UUID
    currency: str
    status: str
    archived: bool


@dataclass(frozen=True, slots=True)
class ShipmentFact:
    id: uuid.UUID
    ref: str
    customer_id: uuid.UUID
    sales_order_id: uuid.UUID | None
    status: str


@dataclass(frozen=True, slots=True)
class InvoiceFact:
    id: uuid.UUID
    ref: str
    customer_id: uuid.UUID
    currency: str
    status: str
    trade_direction: str
    issue_date: date
    # Settled before EximFlow (settled minus what live allocations applied), less what opening
    # realisation entries already realise (ADR 0114 §3).
    unrealised_opening: Decimal


@dataclass(frozen=True, slots=True)
class RealisationFact:
    id: uuid.UUID
    invoice_id: uuid.UUID
    declaration_ref: str | None
    amount: Decimal
    realised_on: date


@dataclass(frozen=True, slots=True)
class SeriesFact:
    key: str
    template: str
    reset: str
    next_value: int
    period_label: str | None


class OpeningLookupRepository:
    """Read-only lookups the open-balance imports resolve rows against: one query per kind of
    record, whole workspace (imports are bounded by the file, not by these)."""

    def __init__(self, db: AsyncSession) -> None:
        self.db = db

    async def products(self) -> builtins.list[ProductFact]:
        stmt = select(Product.id, Product.sku, Product.name, Product.unit, Product.archived_at)
        return [
            ProductFact(r[0], r[1], r[2], r[3], r[4] is not None)
            for r in (await self.db.execute(stmt)).tuples()
        ]

    async def product_units(self) -> builtins.list[tuple[uuid.UUID, str, Decimal]]:
        stmt = select(ProductUnit.product_id, ProductUnit.unit, ProductUnit.factor)
        return [(r[0], r[1], r[2]) for r in (await self.db.execute(stmt)).tuples()]

    async def units(self) -> builtins.list[tuple[str, str, Decimal | None]]:
        stmt = select(Unit.code, Unit.kind, Unit.factor_to_base)
        return [(r[0], r[1], r[2]) for r in (await self.db.execute(stmt)).tuples()]

    async def port_codes(self) -> frozenset[str]:
        return frozenset((await self.db.execute(select(Port.unlocode))).scalars())

    async def price_lists(self) -> builtins.list[tuple[uuid.UUID, str, str]]:
        """Live lists: id, name, reference."""
        stmt = select(PriceList.id, PriceList.name, PriceList.ref).where(
            PriceList.archived_at.is_(None)
        )
        return [(r[0], r[1], r[2]) for r in (await self.db.execute(stmt)).tuples()]

    async def payment_terms(self) -> builtins.list[tuple[uuid.UUID, str]]:
        stmt = select(PaymentTerm.id, PaymentTerm.name).where(PaymentTerm.archived_at.is_(None))
        return [(r[0], r[1]) for r in (await self.db.execute(stmt)).tuples()]

    async def orders(self) -> builtins.list[OrderFact]:
        stmt = select(
            SalesOrder.id,
            SalesOrder.ref,
            SalesOrder.pi_number,
            SalesOrder.customer_id,
            SalesOrder.currency,
            SalesOrder.status,
            SalesOrder.archived_at,
        )
        return [
            OrderFact(r[0], r[1], r[2], r[3], r[4], r[5], r[6] is not None)
            for r in (await self.db.execute(stmt)).tuples()
        ]

    async def order_lines(self) -> builtins.list[OrderLineFact]:
        stmt = select(
            SalesOrderLine.id,
            SalesOrderLine.sales_order_id,
            SalesOrderLine.product_id,
            SalesOrderLine.unit,
            SalesOrderLine.quantity,
        ).order_by(SalesOrderLine.sales_order_id, SalesOrderLine.line_no)
        return [OrderLineFact(*r) for r in (await self.db.execute(stmt)).tuples()]

    async def shipments(self) -> builtins.list[ShipmentFact]:
        stmt = select(
            Shipment.id,
            Shipment.ref,
            Shipment.customer_id,
            Shipment.sales_order_id,
            Shipment.status,
        ).where(Shipment.archived_at.is_(None))
        return [ShipmentFact(*r) for r in (await self.db.execute(stmt)).tuples()]

    async def invoices(self) -> builtins.list[InvoiceFact]:
        applied = (
            select(
                PaymentAllocation.invoice_id.label("invoice_id"),
                func.sum(PaymentAllocation.invoice_amount + PaymentAllocation.bank_charges).label(
                    "amount"
                ),
            )
            .where(PaymentAllocation.reversed_at.is_(None))
            .group_by(PaymentAllocation.invoice_id)
            .subquery()
        )
        realised = (
            select(
                RealisationRecord.invoice_id.label("invoice_id"),
                func.sum(RealisationRecord.amount).label("amount"),
            )
            .where(
                RealisationRecord.payment_id.is_(None),
                RealisationRecord.status != RealisationStatus.CANCELLED.value,
            )
            .group_by(RealisationRecord.invoice_id)
            .subquery()
        )
        stmt = (
            select(
                Invoice.id,
                Invoice.ref,
                Invoice.customer_id,
                Invoice.currency,
                Invoice.status,
                Invoice.trade_direction,
                Invoice.issue_date,
                Invoice.settled_amount
                - func.coalesce(applied.c.amount, 0)
                - func.coalesce(realised.c.amount, 0),
            )
            .outerjoin(applied, applied.c.invoice_id == Invoice.id)
            .outerjoin(realised, realised.c.invoice_id == Invoice.id)
            .where(Invoice.ref.is_not(None))
        )
        return [
            InvoiceFact(r[0], str(r[1]), r[2], r[3], r[4], r[5], r[6], Decimal(r[7]))
            for r in (await self.db.execute(stmt)).tuples()
        ]

    async def realisations(self) -> builtins.list[RealisationFact]:
        stmt = select(
            RealisationRecord.id,
            RealisationRecord.invoice_id,
            RealisationRecord.declaration_ref,
            RealisationRecord.amount,
            RealisationRecord.realised_on,
        ).where(RealisationRecord.status != RealisationStatus.CANCELLED.value)
        return [RealisationFact(*r) for r in (await self.db.execute(stmt)).tuples()]

    async def lc_numbers(self) -> builtins.list[tuple[uuid.UUID, str]]:
        stmt = select(LetterOfCredit.id, LetterOfCredit.lc_number)
        # #349: an import LC application has no number yet (ADR 0397): nothing to match.
        return [(i, n) for i, n in (await self.db.execute(stmt)).tuples() if n is not None]

    async def series(self) -> builtins.list[SeriesFact]:
        stmt = select(
            NumberingSeries.key,
            NumberingSeries.template,
            NumberingSeries.reset,
            NumberingSeries.next_value,
            NumberingSeries.period_label,
        )
        return [SeriesFact(*r) for r in (await self.db.execute(stmt)).tuples()]

    async def manual_rates(self, quote: str) -> dict[tuple[str, date], Decimal]:
        """Live manual FX rates into `quote` (the base currency), by (base, day)."""
        stmt = select(FxRateRecord.base, FxRateRecord.rate_date, FxRateRecord.rate).where(
            FxRateRecord.quote == quote,
            FxRateRecord.source == FxRateSource.MANUAL.value,
            FxRateRecord.archived_at.is_(None),
        )
        return {(r[0], r[1]): r[2] for r in (await self.db.execute(stmt)).tuples()}


class ImportedRecordRepository(BaseRepository[ImportedRecord]):
    model = ImportedRecord

    async def for_import(self, import_id: uuid.UUID) -> builtins.list[ImportedRecord]:
        stmt = (
            select(ImportedRecord)
            .where(ImportedRecord.import_id == import_id)
            .order_by(ImportedRecord.created_at, ImportedRecord.id)
        )
        return list((await self.db.execute(stmt)).scalars())

    async def of_subject(self, subject_type: str, subject_id: uuid.UUID) -> ImportedRecord | None:
        stmt = select(ImportedRecord).where(
            ImportedRecord.subject_type == subject_type, ImportedRecord.subject_id == subject_id
        )
        return (await self.db.execute(stmt)).scalar_one_or_none()
