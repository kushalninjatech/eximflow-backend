"""Read-only aggregates for the owner dashboard (HOM-04, ADR 0123). Tenant-scoped through RLS.
Each method is one statement whatever the size of the workspace.

For a member limited to some legal entities (ADR 0130 §3) every entity-scoped table a statement
reads carries an explicit `entity_id IN (...)` (`_in_scope`), not only the ORM's loader criteria:
each figure and list then comes from those entities' records alone. Unrestricted readers' SQL is
unchanged. Approvals carry no entity; the service leaves them out for a restricted member."""

from __future__ import annotations

import builtins
import uuid
from dataclasses import dataclass
from datetime import date, datetime, timedelta
from decimal import Decimal
from typing import Any

from sqlalchemy import case, exists, func, or_, select, tuple_
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy.sql.elements import ColumnElement

from app.core.approval_constants import ApprovalStatus
from app.core.constants import TradeDirection
from app.core.exceptions import BadRequestError
from app.core.order_constants import PurchaseOrderStatus, QuotationStatus, SalesOrderStatus
from app.core.pagination import clamp_limit, decode_cursor, encode_cursor
from app.core.payment_constants import (
    ISSUED_INVOICE_STATUSES,
    OPEN_INVOICE_STATUSES,
    InvoiceKind,
    PaymentStatus,
    RealisationStatus,
)
from app.core.shipment_constants import ACTIVE_STATUSES, RiskLevel, ShipmentPhase, ShipmentStatus
from app.db.entities import entity_scope
from app.models.approval import Approval
from app.models.dashboard import Dashboard
from app.models.orders import PurchaseOrder, Quotation, SalesOrder
from app.models.party import Party
from app.models.payments import IncentiveClaim, Invoice, PaymentReceived, RealisationRecord
from app.models.shipment import Shipment

OPEN_ORDER_STATUSES = (
    SalesOrderStatus.PI_ISSUED.value,
    SalesOrderStatus.CONFIRMED.value,
    SalesOrderStatus.PARTIALLY_SHIPPED.value,
)
_OPEN = tuple(s.value for s in OPEN_INVOICE_STATUSES)
_ISSUED = tuple(s.value for s in ISSUED_INVOICE_STATUSES)
_NAME = func.coalesce(Party.display_name, Party.legal_name)
# Claims still to be paid out: what the incentives-pending report (RPT-08) lists.
_OPEN_CLAIMS = ("eligible", "blocked", "claimed", "sanctioned")
# The export register's value of an invoice: net of credit and debit notes (RPT-09).
_INVOICE_VALUE = Invoice.total_amount + Invoice.debited_amount - Invoice.credited_amount


@dataclass(frozen=True)
class OrderBookRow:
    currency: str
    orders: int
    value: Decimal
    invoiced: Decimal
    balance: Decimal
    delayed: int
    unpriced: int


@dataclass(frozen=True)
class SumRow:
    currency: str
    amount: Decimal
    count: int


@dataclass(frozen=True)
class CustomerSumRow:
    party_id: uuid.UUID
    name: str
    currency: str
    amount: Decimal
    count: int


@dataclass(frozen=True)
class ProgrammeSumRow:
    pack_code: str
    programme_code: str
    currency: str
    amount: Decimal
    count: int


@dataclass(frozen=True)
class PipelineCounts:
    quoted: int
    ordered: int
    in_production: int
    ready_to_ship: int
    on_the_water: int


@dataclass(frozen=True)
class ProceedsInvoice:
    id: uuid.UUID
    ref: str | None
    issue_date: date
    currency: str
    outstanding: Decimal
    customer_name: str | None
    shipment_id: uuid.UUID | None


@dataclass(frozen=True)
class ProceedsRecord:
    id: uuid.UUID
    invoice_id: uuid.UUID
    invoice_ref: str | None
    currency: str
    amount: Decimal
    deadline: date
    customer_name: str | None
    shipment_id: uuid.UUID | None


@dataclass(frozen=True)
class ApprovalStats:
    count: int
    oldest_at: datetime | None
    over_a_day: int


class DashboardRepository:
    def __init__(self, db: AsyncSession) -> None:
        self.db = db

    def _in_scope(self, *models: Any) -> builtins.list[ColumnElement[bool]]:
        """`entity_id IN (...)` on each entity-scoped model for a restricted member (#101)."""
        scope = entity_scope(self.db.sync_session)
        if scope is None:
            return []
        allowed = sorted(scope)
        return [m.entity_id.in_(allowed) for m in models]

    async def order_book(self, today: date) -> builtins.list[OrderBookRow]:
        """Open sales orders per currency: value, issued commercial invoices, balance."""
        invoiced = (
            select(
                Invoice.sales_order_id.label("sales_order_id"),
                func.sum(Invoice.total_amount).label("invoiced"),
            )
            .where(
                Invoice.kind == InvoiceKind.COMMERCIAL.value,
                Invoice.status.in_(_ISSUED),
                *self._in_scope(Invoice),
            )
            .group_by(Invoice.sales_order_id)
            .subquery()
        )
        done = func.coalesce(invoiced.c.invoiced, 0)
        total = func.coalesce(SalesOrder.total_amount, 0)
        stmt = (
            select(
                SalesOrder.currency,
                func.count(SalesOrder.id),
                func.sum(total),
                func.sum(done),
                func.sum(func.greatest(total - done, 0)),
                func.count(SalesOrder.id).filter(SalesOrder.latest_ship_date < today),
                func.count(SalesOrder.id).filter(SalesOrder.total_amount.is_(None)),
            )
            .outerjoin(invoiced, invoiced.c.sales_order_id == SalesOrder.id)
            .where(
                SalesOrder.status.in_(OPEN_ORDER_STATUSES),
                SalesOrder.archived_at.is_(None),
                *self._in_scope(SalesOrder),
            )
            .group_by(SalesOrder.currency)
            .order_by(SalesOrder.currency)
        )
        return [
            OrderBookRow(
                r[0],
                int(r[1]),
                Decimal(r[2] or 0),
                Decimal(r[3] or 0),
                Decimal(r[4] or 0),
                int(r[5]),
                int(r[6]),
            )
            for r in (await self.db.execute(stmt)).all()
        ]

    async def received(self, date_from: date, date_to: date) -> builtins.list[SumRow]:
        stmt = (
            select(PaymentReceived.currency, func.sum(PaymentReceived.amount), func.count())
            .where(
                PaymentReceived.value_date >= date_from,
                PaymentReceived.value_date <= date_to,
                *self._in_scope(PaymentReceived),
            )
            .group_by(PaymentReceived.currency)
            .order_by(PaymentReceived.currency)
        )
        return [
            SumRow(r[0], Decimal(r[1] or 0), int(r[2])) for r in (await self.db.execute(stmt)).all()
        ]

    async def due_between(self, date_from: date, date_to: date) -> builtins.list[SumRow]:
        """Outstanding on open invoices due in [date_from, date_to]."""
        stmt = (
            select(Invoice.currency, func.sum(Invoice.outstanding_amount), func.count())
            .where(
                Invoice.status.in_(_OPEN),
                Invoice.due_date >= date_from,
                Invoice.due_date <= date_to,
                *self._in_scope(Invoice),
            )
            .group_by(Invoice.currency)
            .order_by(Invoice.currency)
        )
        return [
            SumRow(r[0], Decimal(r[1] or 0), int(r[2])) for r in (await self.db.execute(stmt)).all()
        ]

    async def unmatched_receipts(self) -> builtins.list[SumRow]:
        left = PaymentReceived.amount - PaymentReceived.allocated_amount
        stmt = (
            select(PaymentReceived.currency, func.sum(left), func.count())
            .where(
                PaymentReceived.status != PaymentStatus.ALLOCATED.value,
                *self._in_scope(PaymentReceived),
            )
            .group_by(PaymentReceived.currency)
            .order_by(PaymentReceived.currency)
        )
        return [
            SumRow(r[0], Decimal(r[1] or 0), int(r[2])) for r in (await self.db.execute(stmt)).all()
        ]

    async def proceeds_invoices(
        self, issued_on_or_before: date, *, limit: int
    ) -> builtins.list[ProceedsInvoice]:
        """Open export commercial invoices old enough that their realisation deadline may be
        near (the caller applies the pack's exact period)."""
        stmt = (
            select(
                Invoice.id,
                Invoice.ref,
                Invoice.issue_date,
                Invoice.currency,
                Invoice.outstanding_amount,
                _NAME,
                Invoice.shipment_id,
            )
            .join(Party, Party.id == Invoice.customer_id)
            .where(
                Invoice.status.in_(_OPEN),
                Invoice.kind == InvoiceKind.COMMERCIAL.value,
                Invoice.trade_direction == TradeDirection.EXPORT.value,
                Invoice.issue_date <= issued_on_or_before,
                *self._in_scope(Invoice),
            )
            .order_by(Invoice.issue_date, Invoice.id)
            .limit(limit)
        )
        return [
            ProceedsInvoice(r[0], r[1], r[2], r[3], Decimal(r[4]), r[5], r[6])
            for r in (await self.db.execute(stmt)).all()
        ]

    async def proceeds_records(self, until: date, *, limit: int) -> builtins.list[ProceedsRecord]:
        """Open realisation records (money in, certificate not complete) due by `until`."""
        stmt = (
            select(
                RealisationRecord.id,
                RealisationRecord.invoice_id,
                Invoice.ref,
                RealisationRecord.currency,
                RealisationRecord.amount,
                RealisationRecord.deadline,
                _NAME,
                RealisationRecord.shipment_id,
            )
            .join(Invoice, Invoice.id == RealisationRecord.invoice_id)
            .join(Party, Party.id == Invoice.customer_id)
            .where(
                RealisationRecord.status == RealisationStatus.OPEN.value,
                RealisationRecord.deadline.is_not(None),
                RealisationRecord.deadline <= until,
                # Realisation records carry no entity: their invoice's decides.
                *self._in_scope(Invoice),
            )
            .order_by(RealisationRecord.deadline, RealisationRecord.id)
            .limit(limit)
        )
        return [
            ProceedsRecord(r[0], r[1], r[2], r[3], Decimal(r[4]), r[5], r[6], r[7])
            for r in (await self.db.execute(stmt)).all()
            if r[5] is not None  # the query asks for a deadline; narrowed for the type
        ]

    async def risk_counts(self) -> dict[str, int]:
        stmt = (
            select(Shipment.risk_level, func.count(Shipment.id))
            .where(
                Shipment.archived_at.is_(None),
                Shipment.status.in_([s.value for s in ACTIVE_STATUSES]),
                Shipment.risk_level.in_([RiskLevel.BLOCKING.value, RiskLevel.WATCH.value]),
                *self._in_scope(Shipment),
            )
            .group_by(Shipment.risk_level)
        )
        return {str(k): int(n) for k, n in (await self.db.execute(stmt)).all()}

    async def at_risk(self, *, limit: int) -> builtins.list[Shipment]:
        severity = case((Shipment.risk_level == RiskLevel.BLOCKING.value, 0), else_=1)
        stmt = (
            select(Shipment)
            .where(
                Shipment.archived_at.is_(None),
                Shipment.status.in_([s.value for s in ACTIVE_STATUSES]),
                Shipment.risk_level.in_([RiskLevel.BLOCKING.value, RiskLevel.WATCH.value]),
                *self._in_scope(Shipment),
            )
            .order_by(severity, Shipment.etd.asc().nulls_last(), Shipment.id)
            .limit(limit)
        )
        return list((await self.db.execute(stmt)).scalars())

    async def approvals(self, now: datetime) -> ApprovalStats:
        """Pending approvals not yet expired: how many, the oldest, how many waited a day."""
        day_ago = now - timedelta(days=1)
        stmt = select(
            func.count(Approval.id),
            func.min(Approval.created_at),
            func.count(Approval.id).filter(Approval.created_at < day_ago),
        ).where(
            Approval.status == ApprovalStatus.PENDING.value,
            or_(Approval.expires_at.is_(None), Approval.expires_at > now),
        )
        count, oldest, over = (await self.db.execute(stmt)).one()
        return ApprovalStats(int(count), oldest, int(over))

    # --- #652 owner dashboard figures
    def _export_invoices(self) -> builtins.list[ColumnElement[bool]]:
        """The export register's rows (RPT-09): issued export commercial invoices."""
        return [
            Invoice.kind == InvoiceKind.COMMERCIAL.value,
            Invoice.trade_direction == TradeDirection.EXPORT.value,
            Invoice.status.in_(_ISSUED),
            *self._in_scope(Invoice),
        ]

    async def turnover(self, date_from: date, date_to: date) -> builtins.list[SumRow]:
        """Export invoice value per currency, by issue date."""
        stmt = (
            select(Invoice.currency, func.sum(_INVOICE_VALUE), func.count())
            .where(
                *self._export_invoices(),
                Invoice.issue_date >= date_from,
                Invoice.issue_date <= date_to,
            )
            .group_by(Invoice.currency)
            .order_by(Invoice.currency)
        )
        return [
            SumRow(r[0], Decimal(r[1] or 0), int(r[2])) for r in (await self.db.execute(stmt)).all()
        ]

    async def turnover_by_customer(
        self, date_from: date, date_to: date
    ) -> builtins.list[CustomerSumRow]:
        """The same value per customer and currency (one grouped statement; the caller ranks)."""
        stmt = (
            select(
                Invoice.customer_id, _NAME, Invoice.currency, func.sum(_INVOICE_VALUE), func.count()
            )
            .join(Party, Party.id == Invoice.customer_id)
            .where(
                *self._export_invoices(),
                Invoice.issue_date >= date_from,
                Invoice.issue_date <= date_to,
            )
            .group_by(Invoice.customer_id, _NAME, Invoice.currency)
            .order_by(Invoice.customer_id, Invoice.currency)
        )
        return [
            CustomerSumRow(r[0], r[1], r[2], Decimal(r[3] or 0), int(r[4]))
            for r in (await self.db.execute(stmt)).all()
        ]

    async def incentives_pending(self) -> builtins.list[ProgrammeSumRow]:
        """Expected less received on open claims, per programme and currency (RPT-08)."""
        pending = IncentiveClaim.expected_amount - func.coalesce(IncentiveClaim.received_amount, 0)
        stmt = (
            select(
                IncentiveClaim.pack_code,
                IncentiveClaim.programme_code,
                IncentiveClaim.currency,
                func.sum(pending),
                func.count(IncentiveClaim.id),
            )
            .join(Shipment, Shipment.id == IncentiveClaim.shipment_id)
            .where(
                IncentiveClaim.status.in_(_OPEN_CLAIMS),
                IncentiveClaim.currency.is_not(None),
                *self._in_scope(IncentiveClaim, Shipment),
            )
            .group_by(
                IncentiveClaim.pack_code, IncentiveClaim.programme_code, IncentiveClaim.currency
            )
            .order_by(IncentiveClaim.programme_code, IncentiveClaim.currency)
        )
        return [
            ProgrammeSumRow(r[0], r[1], str(r[2]), Decimal(r[3] or 0), int(r[4]))
            for r in (await self.db.execute(stmt)).all()
        ]

    async def pipeline_counts(self) -> PipelineCounts:
        """Quoted, ordered, in production, ready to ship and on the water: three statements."""
        quoted = (
            await self.db.execute(
                select(func.count(Quotation.id)).where(
                    Quotation.status == QuotationStatus.SENT.value,
                    Quotation.archived_at.is_(None),
                    *self._in_scope(Quotation),
                )
            )
        ).scalar_one()
        in_production = exists().where(
            PurchaseOrder.sales_order_id == SalesOrder.id,
            PurchaseOrder.status == PurchaseOrderStatus.IN_PRODUCTION.value,
            PurchaseOrder.archived_at.is_(None),
        )
        shipped = exists().where(
            Shipment.sales_order_id == SalesOrder.id,
            Shipment.status != ShipmentStatus.CANCELLED.value,
        )
        producing = (
            SalesOrder.status.in_(
                [SalesOrderStatus.CONFIRMED.value, SalesOrderStatus.PARTIALLY_SHIPPED.value]
            )
            & in_production
        )
        waiting = (
            SalesOrder.status.in_(
                [SalesOrderStatus.PI_ISSUED.value, SalesOrderStatus.CONFIRMED.value]
            )
            & ~producing
            & ~shipped
        )
        orders = (
            await self.db.execute(
                select(
                    func.count(SalesOrder.id).filter(waiting),
                    func.count(SalesOrder.id).filter(producing),
                ).where(SalesOrder.archived_at.is_(None), *self._in_scope(SalesOrder))
            )
        ).one()
        phases = dict(
            (
                await self.db.execute(
                    select(Shipment.phase, func.count(Shipment.id))
                    .where(
                        Shipment.archived_at.is_(None),
                        Shipment.status != ShipmentStatus.CANCELLED.value,
                        Shipment.phase.in_(
                            [ShipmentPhase.PRE_SHIPMENT.value, ShipmentPhase.IN_TRANSIT.value]
                        ),
                        *self._in_scope(Shipment),
                    )
                    .group_by(Shipment.phase)
                )
            ).all()
        )
        return PipelineCounts(
            quoted=int(quoted),
            ordered=int(orders[0]),
            in_production=int(orders[1]),
            ready_to_ship=int(phases.get(ShipmentPhase.PRE_SHIPMENT.value, 0)),
            on_the_water=int(phases.get(ShipmentPhase.IN_TRANSIT.value, 0)),
        )

    # --- end #652


# --- #253 dashboards (saved sets of report widgets)
class DashboardDefinitionRepository:
    """Saved dashboards. `user` dashboards are visible to their owner only, `team` ones to every
    member (the visibility rule of saved views); tenant isolation is RLS."""

    def __init__(self, db: AsyncSession) -> None:
        self.db = db

    @staticmethod
    def _visible(user_id: uuid.UUID) -> ColumnElement[bool]:
        return or_(Dashboard.scope == "team", Dashboard.owner_user_id == user_id)

    async def add(self, dashboard: Dashboard) -> Dashboard:
        self.db.add(dashboard)
        await self.db.flush()
        return dashboard

    async def flush(self) -> None:
        await self.db.flush()

    async def refresh(self, dashboard: Dashboard) -> None:
        await self.db.refresh(dashboard)

    async def get_visible(
        self, dashboard_id: uuid.UUID, user_id: uuid.UUID, *, lock: bool = False
    ) -> Dashboard | None:
        """A dashboard the user may see, archived or not."""
        stmt = select(Dashboard).where(Dashboard.id == dashboard_id, self._visible(user_id))
        if lock:
            stmt = stmt.with_for_update()
        return (await self.db.execute(stmt)).scalar_one_or_none()

    async def live_default(self, *, lock: bool = False) -> Dashboard | None:
        stmt = select(Dashboard).where(Dashboard.is_default, Dashboard.archived_at.is_(None))
        if lock:
            stmt = stmt.with_for_update()
        return (await self.db.execute(stmt)).scalar_one_or_none()

    async def search(
        self,
        user_id: uuid.UUID,
        *,
        scope: str | None,
        include_archived: bool,
        cursor: str | None,
        limit: int | None,
    ) -> tuple[builtins.list[Dashboard], str | None]:
        """The user's own and the team's dashboards by `(lower(name), id)`, keyset-paged."""
        folded = func.lower(Dashboard.name)
        stmt = select(Dashboard, folded.label("folded")).where(self._visible(user_id))
        if scope is not None:
            stmt = stmt.where(Dashboard.scope == scope)
        if not include_archived:
            stmt = stmt.where(Dashboard.archived_at.is_(None))
        if cursor is not None:
            after = decode_cursor(cursor, arity=2)
            if not isinstance(after[0], str) or not isinstance(after[1], uuid.UUID):
                raise BadRequestError("This page link is no longer valid. Reload the list.")
            stmt = stmt.where(tuple_(folded, Dashboard.id) > tuple_(*after))
        size = clamp_limit(limit)
        rows = list(
            (await self.db.execute(stmt.order_by(folded, Dashboard.id).limit(size + 1))).all()
        )
        page = [row[0] for row in rows[:size]]
        if len(rows) <= size:
            return page, None
        return page, encode_cursor((rows[size - 1][1], rows[size - 1][0].id))


# --- #670 owner dashboard profit
@dataclass(frozen=True)
class InvoicedShipment:
    shipment_id: uuid.UUID
    ref: str
    first_issue_date: date


class OwnerProfitRepository(DashboardRepository):
    async def shipments_invoiced_between(
        self, date_from: date, date_to: date, limit: int
    ) -> builtins.list[InvoicedShipment]:
        """Live shipments whose first issued export commercial invoice (the #652 turnover set)
        was issued in the range, most recent first; one statement, `limit` rows at most."""
        first = func.min(Invoice.issue_date)
        stmt = (
            select(Invoice.shipment_id, Shipment.ref, first)
            .join(Shipment, Shipment.id == Invoice.shipment_id)
            .where(
                *self._export_invoices(),
                Invoice.shipment_id.is_not(None),
                Shipment.archived_at.is_(None),
                *self._in_scope(Shipment),
            )
            .group_by(Invoice.shipment_id, Shipment.ref)
            .having(first >= date_from, first <= date_to)
            .order_by(first.desc(), Shipment.ref, Invoice.shipment_id)
            .limit(limit)
        )
        return [
            InvoicedShipment(r[0], r[1], r[2])
            for r in (await self.db.execute(stmt)).all()
            if r[0] is not None
        ]


# --- end #670
