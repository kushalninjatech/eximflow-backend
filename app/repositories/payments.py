"""Data access for receivables, payments, allocations, FX rates, settings, reminders, realisation
records and incentive claims (tenant-scoped by RLS; ADR 0043-0045).

Lists are keyset-paginated newest first. Ageing groups use one aggregate query with a CASE on the
due date relative to the tenant's today, and one window query for the first rows of every group.
"""

from __future__ import annotations

import builtins
import typing
import uuid
from collections.abc import Sequence
from dataclasses import dataclass
from datetime import date, timedelta
from decimal import Decimal

from sqlalchemy import ColumnElement, String, case, cast, func, or_, select
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy.orm import aliased

from app.core.approval_constants import ActionType, ApprovalStatus, AutomationKey
from app.core.payment_constants import (
    OPEN_INCENTIVE_STATUSES,
    OPEN_INVOICE_STATUSES,
    AgeingBucket,
    InvoiceGroupBy,
    InvoiceKind,
    InvoiceStatus,
    PaymentStatus,
)
from app.models.approval import Approval
from app.models.orders import SalesOrder
from app.models.party import Party
from app.models.payments import (
    FxRateRecord,
    IncentiveClaim,
    Invoice,
    PaymentAllocation,
    PaymentReceived,
    PaymentReminder,
    PaymentSettings,
    RealisationRecord,
)
from app.models.shipment import Shipment
from app.repositories.activity import AuditRepository, EventRepository
from app.repositories.base import BaseRepository
from app.repositories.company import CompanyBankAccountRepository
from app.repositories.identity import TenantRepository
from app.repositories.orders import SalesOrderRepository
from app.repositories.party import ContactRepository, PartyRepository
from app.repositories.reliability import TimerRepository
from app.repositories.shipment import ShipmentRepository

_OPEN = tuple(s.value for s in OPEN_INVOICE_STATUSES)


def bucket_expr(today: date) -> ColumnElement[str]:
    """The ageing bucket of an invoice as SQL (mirrors `services/payments/ageing.bucket_for`)."""
    return case(
        (Invoice.due_date >= today, AgeingBucket.CURRENT.value),
        (Invoice.due_date >= today - timedelta(days=30), AgeingBucket.D1_30.value),
        (Invoice.due_date >= today - timedelta(days=60), AgeingBucket.D31_60.value),
        (Invoice.due_date >= today - timedelta(days=90), AgeingBucket.D61_90.value),
        else_=AgeingBucket.D90_PLUS.value,
    )


@dataclass(frozen=True)
class InvoiceFilters:
    statuses: tuple[str, ...] | None = None
    customer_id: uuid.UUID | None = None
    shipment_id: uuid.UUID | None = None
    sales_order_id: uuid.UUID | None = None
    # Inclusive due-date bounds of an ageing bucket (open invoices only).
    due_from: date | None = None
    due_to: date | None = None
    q: str | None = None


@dataclass(frozen=True)
class GroupStat:
    key: str | None
    currency: str
    count: int
    outstanding: Decimal


@dataclass(frozen=True)
class AgeingRow:
    bucket: str
    currency: str
    count: int
    outstanding: Decimal


@dataclass(frozen=True)
class MatchableInvoice:
    invoice: Invoice
    customer_name: str
    sales_order_ref: str | None
    shipment_ref: str | None


@dataclass(frozen=True)
class SettledRow:
    customer_id: uuid.UUID
    due_date: date
    settled_on: date


@dataclass(frozen=True)
class CurrencyTotal:
    currency: str
    amount: Decimal
    count: int


class InvoiceRepository(BaseRepository[Invoice]):
    model = Invoice

    async def get_one(self, invoice_id: uuid.UUID, *, lock: bool = False) -> Invoice | None:
        stmt = select(Invoice).where(Invoice.id == invoice_id)
        if lock:
            stmt = stmt.with_for_update()
        return (await self.db.execute(stmt)).scalar_one_or_none()

    async def lock_many(self, ids: Sequence[uuid.UUID]) -> dict[uuid.UUID, Invoice]:
        """Row locks in id order, so two allocations over the same invoices can't deadlock."""
        stmt = select(Invoice).where(Invoice.id.in_(ids)).order_by(Invoice.id).with_for_update()
        return {i.id: i for i in (await self.db.execute(stmt)).scalars()}

    def _where(self, f: InvoiceFilters) -> builtins.list[ColumnElement[bool]]:
        where: list[ColumnElement[bool]] = []
        if f.statuses:
            where.append(Invoice.status.in_(f.statuses))
        if f.customer_id:
            where.append(Invoice.customer_id == f.customer_id)
        if f.shipment_id:
            where.append(Invoice.shipment_id == f.shipment_id)
        if f.sales_order_id:
            where.append(Invoice.sales_order_id == f.sales_order_id)
        if f.due_from is not None or f.due_to is not None:
            where.append(Invoice.status.in_(_OPEN))
            if f.due_from is not None:
                where.append(Invoice.due_date >= f.due_from)
            if f.due_to is not None:
                where.append(Invoice.due_date <= f.due_to)
        if f.q:
            pattern = f"%{f.q.strip().replace('%', '').replace('_', '')}%"
            where.append(
                or_(
                    Invoice.ref.ilike(pattern),
                    Invoice.pi_number.ilike(pattern),
                    Invoice.buyer_reference.ilike(pattern),
                )
            )
        return where

    async def search(
        self, f: InvoiceFilters, *, cursor: str | None, limit: int | None
    ) -> tuple[builtins.list[Invoice], str | None]:
        stmt = select(Invoice).where(*self._where(f))
        return await self.page(
            stmt, sort=[Invoice.created_at, Invoice.id], cursor=cursor, limit=limit, descending=True
        )

    def _group_col(self, group: InvoiceGroupBy, today: date) -> ColumnElement[str]:
        if group is InvoiceGroupBy.BUCKET:
            return bucket_expr(today)
        return cast(Invoice.customer_id, String)

    async def group_stats(
        self, f: InvoiceFilters, group: InvoiceGroupBy, today: date
    ) -> builtins.list[GroupStat]:
        col = self._group_col(group, today).label("g")
        stmt = (
            select(col, Invoice.currency, func.count(), func.sum(Invoice.outstanding_amount))
            .where(*self._where(f))
            .group_by(col, Invoice.currency)
        )
        rows = (await self.db.execute(stmt)).tuples().all()
        return [
            GroupStat(
                typing.cast(str | None, r[0]), r[1], int(r[2]), typing.cast(Decimal, r[3] or 0)
            )
            for r in rows
        ]

    async def group_heads(
        self, f: InvoiceFilters, group: InvoiceGroupBy, today: date, per_group: int
    ) -> builtins.list[tuple[Invoice, str, int]]:
        """The newest `per_group + 1` invoices of every group (the extra one says "there is more")."""
        col = self._group_col(group, today)
        rn = (
            func.row_number()
            .over(partition_by=col, order_by=(Invoice.created_at.desc(), Invoice.id.desc()))
            .label("rn")
        )
        sub = select(Invoice).add_columns(col.label("g"), rn).where(*self._where(f)).subquery()
        row = aliased(Invoice, sub)
        stmt = select(row, sub.c.g, sub.c.rn).where(sub.c.rn <= per_group + 1).order_by(sub.c.rn)
        return [(r[0], str(r[1]), int(r[2])) for r in (await self.db.execute(stmt)).all()]

    async def ageing(self, today: date) -> builtins.list[AgeingRow]:
        col = bucket_expr(today).label("bucket")
        stmt = (
            select(col, Invoice.currency, func.count(), func.sum(Invoice.outstanding_amount))
            .where(Invoice.status.in_(_OPEN))
            .group_by(col, Invoice.currency)
        )
        rows = (await self.db.execute(stmt)).tuples().all()
        return [AgeingRow(r[0], r[1], int(r[2]), typing.cast(Decimal, r[3] or 0)) for r in rows]

    async def open_for_matching(self, *, limit: int = 500) -> builtins.list[MatchableInvoice]:
        """Open invoices with what a payer may quote: customer name, order and shipment refs."""
        stmt = (
            select(Invoice, Party.legal_name, SalesOrder.ref, Shipment.ref)
            .join(Party, Party.id == Invoice.customer_id)
            .outerjoin(SalesOrder, SalesOrder.id == Invoice.sales_order_id)
            .outerjoin(Shipment, Shipment.id == Invoice.shipment_id)
            .where(Invoice.status.in_(_OPEN), Invoice.outstanding_amount > 0)
            .order_by(Invoice.due_date, Invoice.id)
            .limit(limit)
        )
        return [
            MatchableInvoice(r[0], r[1], r[2], r[3]) for r in (await self.db.execute(stmt)).all()
        ]

    async def invoiced_total(self, sales_order_id: uuid.UUID, kind: InvoiceKind) -> Decimal:
        stmt = select(func.coalesce(func.sum(Invoice.total_amount), 0)).where(
            Invoice.sales_order_id == sales_order_id,
            Invoice.kind == kind.value,
            Invoice.status != InvoiceStatus.CANCELLED.value,
        )
        return Decimal((await self.db.execute(stmt)).scalar_one())

    async def settled_history(
        self, customer_ids: Sequence[uuid.UUID], *, per_customer: int
    ) -> builtins.list[SettledRow]:
        """The most recent settled invoices per customer (by due date), for payment patterns."""
        if not customer_ids:
            return []
        rn = (
            func.row_number()
            .over(partition_by=Invoice.customer_id, order_by=Invoice.due_date.desc())
            .label("rn")
        )
        sub = (
            select(Invoice.customer_id, Invoice.due_date, Invoice.settled_on, rn)
            .where(
                Invoice.customer_id.in_(customer_ids),
                Invoice.status == InvoiceStatus.PAID.value,
                Invoice.settled_on.is_not(None),
            )
            .subquery()
        )
        stmt = select(sub.c.customer_id, sub.c.due_date, sub.c.settled_on).where(
            sub.c.rn <= per_customer
        )
        return [SettledRow(r[0], r[1], r[2]) for r in (await self.db.execute(stmt)).all()]

    async def overdue_count_for_shipment(self, shipment_id: uuid.UUID, today: date) -> int:
        stmt = select(func.count()).where(
            Invoice.shipment_id == shipment_id,
            Invoice.status.in_(_OPEN),
            Invoice.due_date < today,
        )
        return int((await self.db.execute(stmt)).scalar_one())

    async def overdue_totals(self, today: date) -> builtins.list[CurrencyTotal]:
        stmt = (
            select(Invoice.currency, func.sum(Invoice.outstanding_amount), func.count())
            .where(Invoice.status.in_(_OPEN), Invoice.due_date < today)
            .group_by(Invoice.currency)
            .order_by(Invoice.currency)
        )
        return [CurrencyTotal(r[0], r[1], int(r[2])) for r in (await self.db.execute(stmt)).all()]

    async def party_names(self, ids: Sequence[uuid.UUID]) -> dict[uuid.UUID, str]:
        if not ids:
            return {}
        stmt = select(Party.id, func.coalesce(Party.display_name, Party.legal_name)).where(
            Party.id.in_(ids)
        )
        return {r[0]: r[1] for r in (await self.db.execute(stmt)).all()}

    async def first_for_shipment(self, shipment_id: uuid.UUID) -> Invoice | None:
        """The first commercial invoice of a shipment (for incentive claims)."""
        stmt = (
            select(Invoice)
            .where(
                Invoice.shipment_id == shipment_id,
                Invoice.kind == InvoiceKind.COMMERCIAL.value,
                Invoice.status != InvoiceStatus.CANCELLED.value,
            )
            .order_by(Invoice.created_at, Invoice.id)
            .limit(1)
        )
        return (await self.db.execute(stmt)).scalar_one_or_none()

    async def refs(self, ids: Sequence[uuid.UUID]) -> dict[uuid.UUID, tuple[str, str]]:
        """id → (ref, currency)."""
        if not ids:
            return {}
        stmt = select(Invoice.id, Invoice.ref, Invoice.currency).where(Invoice.id.in_(ids))
        return {r[0]: (r[1], r[2]) for r in (await self.db.execute(stmt)).all()}


class PaymentRepository(BaseRepository[PaymentReceived]):
    model = PaymentReceived

    async def get_one(self, payment_id: uuid.UUID, *, lock: bool = False) -> PaymentReceived | None:
        stmt = select(PaymentReceived).where(PaymentReceived.id == payment_id)
        if lock:
            stmt = stmt.with_for_update()
        return (await self.db.execute(stmt)).scalar_one_or_none()

    async def search(
        self,
        *,
        statuses: Sequence[str] | None,
        payer_party_id: uuid.UUID | None,
        cursor: str | None,
        limit: int | None,
    ) -> tuple[builtins.list[PaymentReceived], str | None]:
        stmt = select(PaymentReceived)
        if statuses:
            stmt = stmt.where(PaymentReceived.status.in_(statuses))
        if payer_party_id:
            stmt = stmt.where(PaymentReceived.payer_party_id == payer_party_id)
        return await self.page(
            stmt,
            sort=[PaymentReceived.created_at, PaymentReceived.id],
            cursor=cursor,
            limit=limit,
            descending=True,
        )

    async def existing_dedupe_keys(self, keys: Sequence[str]) -> set[str]:
        if not keys:
            return set()
        stmt = select(PaymentReceived.dedupe_key).where(PaymentReceived.dedupe_key.in_(keys))
        return {k for k in (await self.db.execute(stmt)).scalars() if k is not None}

    async def other_with_reference(self, bank_reference: str, exclude: uuid.UUID) -> int:
        stmt = select(func.count()).where(
            func.upper(PaymentReceived.bank_reference) == bank_reference.upper(),
            PaymentReceived.id != exclude,
        )
        return int((await self.db.execute(stmt)).scalar_one())

    async def unallocated_totals(self) -> builtins.list[CurrencyTotal]:
        left = PaymentReceived.amount - PaymentReceived.allocated_amount
        stmt = (
            select(PaymentReceived.currency, func.sum(left), func.count())
            .where(PaymentReceived.status != PaymentStatus.ALLOCATED.value)
            .group_by(PaymentReceived.currency)
            .order_by(PaymentReceived.currency)
        )
        return [CurrencyTotal(r[0], r[1], int(r[2])) for r in (await self.db.execute(stmt)).all()]


class AllocationRepository(BaseRepository[PaymentAllocation]):
    model = PaymentAllocation

    async def for_payment(self, payment_id: uuid.UUID) -> builtins.list[PaymentAllocation]:
        stmt = (
            select(PaymentAllocation)
            .where(PaymentAllocation.payment_id == payment_id)
            .order_by(PaymentAllocation.created_at, PaymentAllocation.id)
        )
        return list((await self.db.execute(stmt)).scalars())

    async def for_invoice(self, invoice_id: uuid.UUID) -> builtins.list[PaymentAllocation]:
        stmt = (
            select(PaymentAllocation)
            .where(PaymentAllocation.invoice_id == invoice_id)
            .order_by(PaymentAllocation.created_at, PaymentAllocation.id)
        )
        return list((await self.db.execute(stmt)).scalars())


class FxRateRepository(BaseRepository[FxRateRecord]):
    model = FxRateRecord

    async def find(
        self, base: str, quote: str, rate_date: date, source: str
    ) -> FxRateRecord | None:
        stmt = select(FxRateRecord).where(
            FxRateRecord.base == base,
            FxRateRecord.quote == quote,
            FxRateRecord.rate_date == rate_date,
            FxRateRecord.source == source,
        )
        return (await self.db.execute(stmt)).scalar_one_or_none()

    async def around(
        self, currencies: Sequence[str], *, on: date, max_age_days: int
    ) -> builtins.list[FxRateRecord]:
        """Rates between any two of `currencies` recorded in the window before `on`."""
        stmt = select(FxRateRecord).where(
            FxRateRecord.base.in_(currencies),
            FxRateRecord.quote.in_(currencies),
            FxRateRecord.rate_date <= on,
            FxRateRecord.rate_date >= on - timedelta(days=max_age_days),
        )
        return list((await self.db.execute(stmt)).scalars())

    async def search(
        self, *, base: str | None, quote: str | None, cursor: str | None, limit: int | None
    ) -> tuple[builtins.list[FxRateRecord], str | None]:
        stmt = select(FxRateRecord)
        if base:
            stmt = stmt.where(FxRateRecord.base == base)
        if quote:
            stmt = stmt.where(FxRateRecord.quote == quote)
        return await self.page(
            stmt,
            sort=[FxRateRecord.created_at, FxRateRecord.id],
            cursor=cursor,
            limit=limit,
            descending=True,
        )


class PaymentSettingsRepository(BaseRepository[PaymentSettings]):
    model = PaymentSettings

    async def current(self, *, lock: bool = False) -> PaymentSettings | None:
        stmt = select(PaymentSettings).limit(1)
        if lock:
            stmt = stmt.with_for_update()
        return (await self.db.execute(stmt)).scalar_one_or_none()


@dataclass(frozen=True)
class ReminderRow:
    reminder: PaymentReminder
    approval_status: str | None


class PaymentReminderRepository(BaseRepository[PaymentReminder]):
    model = PaymentReminder

    async def for_invoice(self, invoice_id: uuid.UUID) -> builtins.list[ReminderRow]:
        stmt = (
            select(PaymentReminder, Approval.status)
            .outerjoin(Approval, Approval.id == PaymentReminder.approval_id)
            .where(PaymentReminder.invoice_id == invoice_id)
            .order_by(PaymentReminder.created_at, PaymentReminder.id)
        )
        return [ReminderRow(r[0], r[1]) for r in (await self.db.execute(stmt)).all()]

    async def waiting_count(self) -> int:
        """Collections reminders waiting in Approvals."""
        stmt = select(func.count()).where(
            Approval.automation == AutomationKey.COLLECTIONS.value,
            Approval.action_type == ActionType.SEND_PAYMENT_REMINDER.value,
            Approval.status == ApprovalStatus.PENDING.value,
        )
        return int((await self.db.execute(stmt)).scalar_one())


class RealisationRepository(BaseRepository[RealisationRecord]):
    model = RealisationRecord

    async def get_one(
        self, record_id: uuid.UUID, *, lock: bool = False
    ) -> RealisationRecord | None:
        stmt = select(RealisationRecord).where(RealisationRecord.id == record_id)
        if lock:
            stmt = stmt.with_for_update()
        return (await self.db.execute(stmt)).scalar_one_or_none()

    async def search(
        self,
        *,
        statuses: Sequence[str] | None,
        stage: str | None,
        invoice_id: uuid.UUID | None,
        shipment_id: uuid.UUID | None,
        cursor: str | None,
        limit: int | None,
    ) -> tuple[builtins.list[RealisationRecord], str | None]:
        stmt = select(RealisationRecord)
        if statuses:
            stmt = stmt.where(RealisationRecord.status.in_(statuses))
        if stage:
            stmt = stmt.where(RealisationRecord.current_stage == stage)
        if invoice_id:
            stmt = stmt.where(RealisationRecord.invoice_id == invoice_id)
        if shipment_id:
            stmt = stmt.where(RealisationRecord.shipment_id == shipment_id)
        return await self.page(
            stmt,
            sort=[RealisationRecord.created_at, RealisationRecord.id],
            cursor=cursor,
            limit=limit,
            descending=True,
        )

    async def open_count(self) -> int:
        stmt = select(func.count()).where(RealisationRecord.status == "open")
        return int((await self.db.execute(stmt)).scalar_one())


class IncentiveRepository(BaseRepository[IncentiveClaim]):
    model = IncentiveClaim

    async def get_one(self, claim_id: uuid.UUID, *, lock: bool = False) -> IncentiveClaim | None:
        stmt = select(IncentiveClaim).where(IncentiveClaim.id == claim_id)
        if lock:
            stmt = stmt.with_for_update()
        return (await self.db.execute(stmt)).scalar_one_or_none()

    async def for_shipment_programme(
        self, shipment_id: uuid.UUID, programme: str
    ) -> IncentiveClaim | None:
        stmt = select(IncentiveClaim).where(
            IncentiveClaim.shipment_id == shipment_id, IncentiveClaim.programme_code == programme
        )
        return (await self.db.execute(stmt)).scalar_one_or_none()

    async def for_shipment(self, shipment_id: uuid.UUID) -> builtins.list[IncentiveClaim]:
        stmt = select(IncentiveClaim).where(IncentiveClaim.shipment_id == shipment_id)
        return list((await self.db.execute(stmt)).scalars())

    async def search(
        self,
        *,
        statuses: Sequence[str] | None,
        programme: str | None,
        shipment_id: uuid.UUID | None,
        cursor: str | None,
        limit: int | None,
    ) -> tuple[builtins.list[IncentiveClaim], str | None]:
        stmt = select(IncentiveClaim)
        if statuses:
            stmt = stmt.where(IncentiveClaim.status.in_(statuses))
        if programme:
            stmt = stmt.where(IncentiveClaim.programme_code == programme)
        if shipment_id:
            stmt = stmt.where(IncentiveClaim.shipment_id == shipment_id)
        return await self.page(
            stmt,
            sort=[IncentiveClaim.created_at, IncentiveClaim.id],
            cursor=cursor,
            limit=limit,
            descending=True,
        )

    async def due_totals(self) -> builtins.list[CurrencyTotal]:
        """Expected minus received on claims still open, per currency."""
        due = func.coalesce(IncentiveClaim.expected_amount, 0) - func.coalesce(
            IncentiveClaim.received_amount, 0
        )
        stmt = (
            select(IncentiveClaim.currency, func.sum(due), func.count())
            .where(
                IncentiveClaim.status.in_([s.value for s in OPEN_INCENTIVE_STATUSES]),
                IncentiveClaim.currency.is_not(None),
            )
            .group_by(IncentiveClaim.currency)
            .order_by(IncentiveClaim.currency)
        )
        return [
            CurrencyTotal(typing.cast(str, r[0]), r[1], int(r[2]))
            for r in (await self.db.execute(stmt)).all()
        ]

    async def blocked_count(self) -> int:
        stmt = select(func.count()).where(IncentiveClaim.status == "blocked")
        return int((await self.db.execute(stmt)).scalar_one())


@dataclass(frozen=True)
class PaymentRepositories:
    invoices: InvoiceRepository
    payments: PaymentRepository
    allocations: AllocationRepository
    fx_rates: FxRateRepository
    settings: PaymentSettingsRepository
    reminders: PaymentReminderRepository
    realisation: RealisationRepository
    incentives: IncentiveRepository

    @classmethod
    def on(cls, session: AsyncSession) -> PaymentRepositories:
        return cls(
            invoices=InvoiceRepository(session),
            payments=PaymentRepository(session),
            allocations=AllocationRepository(session),
            fx_rates=FxRateRepository(session),
            settings=PaymentSettingsRepository(session),
            reminders=PaymentReminderRepository(session),
            realisation=RealisationRepository(session),
            incentives=IncentiveRepository(session),
        )


@dataclass(frozen=True)
class PaymentLookups:
    """Other modules' data the payments services read (and the shared audit/events/timers)."""

    parties: PartyRepository
    contacts: ContactRepository
    sales_orders: SalesOrderRepository
    shipments: ShipmentRepository
    tenants: TenantRepository
    timers: TimerRepository
    audit: AuditRepository
    events: EventRepository
    # Our own accounts: a payment lands in the default account of its currency (ADR 0078).
    bank_accounts: CompanyBankAccountRepository

    @classmethod
    def on(cls, session: AsyncSession) -> PaymentLookups:
        return cls(
            parties=PartyRepository(session),
            contacts=ContactRepository(session),
            sales_orders=SalesOrderRepository(session),
            shipments=ShipmentRepository(session),
            tenants=TenantRepository(session),
            timers=TimerRepository(session),
            audit=AuditRepository(session),
            events=EventRepository(session),
            bank_accounts=CompanyBankAccountRepository(session),
        )
