"""Data access for commission accruals (ADR 0411, #260). Tenant-scoped by RLS; lists are
keyset-paginated, newest first. Facts about invoices, orders, agreements and quantities are read
here in one query per call, never per row."""

from __future__ import annotations

import builtins
import uuid
from collections.abc import Iterable, Sequence
from decimal import Decimal

from sqlalchemy import func, select
from sqlalchemy.dialects.postgresql import insert

from app.models.commission import CommissionAgreement
from app.models.commission_accrual import CommissionAccrual
from app.models.money import OutgoingPayment
from app.models.orders import SalesOrder, SalesOrderLine
from app.models.party import Party
from app.models.payments import Invoice, InvoiceNote, PaymentAllocation
from app.models.shipment import ShipmentLine
from app.repositories.base import BaseRepository


class CommissionAccrualRepository(BaseRepository[CommissionAccrual]):
    model = CommissionAccrual

    # ---------------------------------------------------------------- accruals

    async def insert_once(self, values: dict[str, object]) -> CommissionAccrual | None:
        """Add an accrual unless one with the same (agreement, source event, source reference)
        exists: the row, or None when the event had already been accrued."""
        stmt = (
            insert(CommissionAccrual)
            .values(**values)
            .on_conflict_do_nothing(index_elements=["agreement_id", "source_event", "source_ref"])
            .returning(CommissionAccrual.id)
        )
        new_id = (await self.db.execute(stmt)).scalar_one_or_none()
        if new_id is None:
            return None
        row = await self.db.get(CommissionAccrual, new_id, populate_existing=True)
        return row

    async def by_source(
        self, agreement_id: uuid.UUID, source_event: str, source_ref: uuid.UUID
    ) -> CommissionAccrual | None:
        stmt = select(CommissionAccrual).where(
            CommissionAccrual.agreement_id == agreement_id,
            CommissionAccrual.source_event == source_event,
            CommissionAccrual.source_ref == source_ref,
        )
        return (await self.db.execute(stmt)).scalar_one_or_none()

    async def by_source_ref(
        self, source_events: Iterable[str], source_refs: Iterable[uuid.UUID]
    ) -> builtins.list[CommissionAccrual]:
        stmt = (
            select(CommissionAccrual)
            .where(
                CommissionAccrual.source_event.in_(list(source_events)),
                CommissionAccrual.source_ref.in_(list(source_refs)),
            )
            .order_by(CommissionAccrual.created_at, CommissionAccrual.id)
        )
        return list((await self.db.execute(stmt)).scalars())

    async def fee_rows(
        self, agreement_id: uuid.UUID, sales_order_id: uuid.UUID
    ) -> builtins.list[CommissionAccrual]:
        stmt = select(CommissionAccrual).where(
            CommissionAccrual.agreement_id == agreement_id,
            CommissionAccrual.sales_order_id == sales_order_id,
            CommissionAccrual.source_event == "order_first_invoice",
        )
        return list((await self.db.execute(stmt)).scalars())

    async def outgoing_payment(self, payment_id: uuid.UUID) -> OutgoingPayment | None:
        return await self.db.get(OutgoingPayment, payment_id)

    async def for_invoice(
        self, invoice_id: uuid.UUID, source_events: Iterable[str]
    ) -> builtins.list[CommissionAccrual]:
        stmt = (
            select(CommissionAccrual)
            .where(
                CommissionAccrual.invoice_id == invoice_id,
                CommissionAccrual.source_event.in_(list(source_events)),
            )
            .order_by(CommissionAccrual.created_at, CommissionAccrual.id)
        )
        return list((await self.db.execute(stmt)).scalars())

    async def many(
        self, ids: Iterable[uuid.UUID], *, lock: bool = False
    ) -> builtins.list[CommissionAccrual]:
        unique = list(set(ids))
        if not unique:
            return []
        stmt = (
            select(CommissionAccrual)
            .where(CommissionAccrual.id.in_(unique))
            .order_by(CommissionAccrual.created_at, CommissionAccrual.id)
        )
        if lock:
            stmt = stmt.with_for_update()
        return list((await self.db.execute(stmt)).scalars())

    async def for_payment(
        self, payment_id: uuid.UUID, *, lock: bool = False
    ) -> builtins.list[CommissionAccrual]:
        stmt = (
            select(CommissionAccrual)
            .where(CommissionAccrual.outgoing_payment_id == payment_id)
            .order_by(CommissionAccrual.created_at, CommissionAccrual.id)
        )
        if lock:
            stmt = stmt.with_for_update()
        return list((await self.db.execute(stmt)).scalars())

    async def search(
        self,
        *,
        agent_id: uuid.UUID | None,
        status: str | None,
        sales_order_id: uuid.UUID | None,
        cursor: str | None,
        limit: int | None,
    ) -> tuple[builtins.list[CommissionAccrual], str | None]:
        stmt = select(CommissionAccrual)
        if agent_id is not None:
            stmt = stmt.where(CommissionAccrual.agent_id == agent_id)
        if status is not None:
            stmt = stmt.where(CommissionAccrual.status == status)
        if sales_order_id is not None:
            stmt = stmt.where(CommissionAccrual.sales_order_id == sales_order_id)
        return await self.page(
            stmt,
            sort=[CommissionAccrual.created_at, CommissionAccrual.id],
            cursor=cursor,
            limit=limit,
            descending=True,
        )

    async def totals(
        self, *, agent_id: uuid.UUID | None
    ) -> builtins.list[tuple[uuid.UUID, str, str, Decimal]]:
        """(agent, currency, status, sum of amounts) over every accrual."""
        stmt = select(
            CommissionAccrual.agent_id,
            CommissionAccrual.currency,
            CommissionAccrual.status,
            func.sum(CommissionAccrual.amount),
        ).group_by(CommissionAccrual.agent_id, CommissionAccrual.currency, CommissionAccrual.status)
        if agent_id is not None:
            stmt = stmt.where(CommissionAccrual.agent_id == agent_id)
        return [(r[0], r[1], r[2], r[3]) for r in (await self.db.execute(stmt)).all()]

    # ---------------------------------------------------------------- lookups

    async def party_names(self, ids: Iterable[uuid.UUID]) -> dict[uuid.UUID, str]:
        unique = list(set(ids))
        if not unique:
            return {}
        stmt = select(Party.id, func.coalesce(Party.display_name, Party.legal_name)).where(
            Party.id.in_(unique)
        )
        return {r[0]: r[1] for r in (await self.db.execute(stmt)).all()}

    async def order_refs(self, ids: Iterable[uuid.UUID]) -> dict[uuid.UUID, str]:
        unique = list(set(ids))
        if not unique:
            return {}
        stmt = select(SalesOrder.id, SalesOrder.ref).where(SalesOrder.id.in_(unique))
        return {r[0]: r[1] for r in (await self.db.execute(stmt)).all()}

    async def invoice_numbers(self, ids: Iterable[uuid.UUID]) -> dict[uuid.UUID, str | None]:
        unique = list(set(ids))
        if not unique:
            return {}
        stmt = select(Invoice.id, Invoice.ref).where(Invoice.id.in_(unique))
        return {r[0]: r[1] for r in (await self.db.execute(stmt)).all()}

    async def credit_note_numbers(self, ids: Iterable[uuid.UUID]) -> dict[uuid.UUID, str]:
        """Credit note id -> its number, in one query (ids that are not credit notes are absent)."""
        unique = list(set(ids))
        if not unique:
            return {}
        stmt = select(InvoiceNote.id, InvoiceNote.ref).where(
            InvoiceNote.id.in_(unique), InvoiceNote.kind == "credit"
        )
        return {r[0]: r[1] for r in (await self.db.execute(stmt)).all()}

    async def invoice(self, invoice_id: uuid.UUID) -> Invoice | None:
        return (
            await self.db.execute(select(Invoice).where(Invoice.id == invoice_id))
        ).scalar_one_or_none()

    async def sales_order(self, order_id: uuid.UUID) -> SalesOrder | None:
        return (
            await self.db.execute(select(SalesOrder).where(SalesOrder.id == order_id))
        ).scalar_one_or_none()

    async def agreement(self, agreement_id: uuid.UUID) -> CommissionAgreement | None:
        """An agreement even when archived: what was earned under it stays owed."""
        return (
            await self.db.execute(
                select(CommissionAgreement).where(CommissionAgreement.id == agreement_id)
            )
        ).scalar_one_or_none()

    async def note(self, note_id: uuid.UUID) -> InvoiceNote | None:
        return (
            await self.db.execute(select(InvoiceNote).where(InvoiceNote.id == note_id))
        ).scalar_one_or_none()

    async def allocations_of_payment(self, payment_id: uuid.UUID) -> Sequence[PaymentAllocation]:
        """Live matches of a receipt to invoices, oldest first."""
        stmt = (
            select(PaymentAllocation)
            .where(
                PaymentAllocation.payment_id == payment_id,
                PaymentAllocation.reversed_at.is_(None),
            )
            .order_by(PaymentAllocation.created_at, PaymentAllocation.id)
        )
        return list((await self.db.execute(stmt)).scalars())

    async def allocation(self, allocation_id: uuid.UUID) -> PaymentAllocation | None:
        return (
            await self.db.execute(
                select(PaymentAllocation).where(PaymentAllocation.id == allocation_id)
            )
        ).scalar_one_or_none()

    async def shipped_quantity(self, shipment_id: uuid.UUID) -> Decimal:
        stmt = select(func.coalesce(func.sum(ShipmentLine.quantity), 0)).where(
            ShipmentLine.shipment_id == shipment_id
        )
        return Decimal((await self.db.execute(stmt)).scalar_one())

    async def ordered_quantity(self, sales_order_id: uuid.UUID) -> Decimal:
        stmt = select(func.coalesce(func.sum(SalesOrderLine.quantity), 0)).where(
            SalesOrderLine.sales_order_id == sales_order_id
        )
        return Decimal((await self.db.execute(stmt)).scalar_one())

    async def set_payment_purpose(self, payment_id: uuid.UUID, purpose: str) -> None:
        """Mark a payment out just drafted for a settlement (its purpose is not a request field)."""
        payment = await self.db.get(OutgoingPayment, payment_id)
        assert payment is not None
        payment.purpose = purpose
        await self.db.flush()
