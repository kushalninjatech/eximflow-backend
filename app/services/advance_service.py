"""Advances against orders (ADR 0121): applying a held advance to the order's commercial invoices,
undoing an application, releasing an advance, and the reads (advances, an order's money).

Holding an advance is a receipt operation (`PaymentService.hold_advance`); applying one creates
ordinary allocations drawn from it (`advance_id`), so realisation, the money track, invoice
details and undo keep working. Lock order everywhere: the receipt, then the advance, then the
invoices (by id).
"""

from __future__ import annotations

import builtins
import uuid
from collections import defaultdict
from collections.abc import Sequence
from decimal import Decimal

from app.core import clock, copy
from app.core.constants import AuditAction
from app.core.exceptions import ConflictError, NotFoundError, UnprocessableError
from app.core.http import ensure_version
from app.core.money_constants import AdvanceStatus
from app.core.payment_constants import (
    ISSUED_INVOICE_STATUSES,
    OPEN_INVOICE_STATUSES,
    AllocationMethod,
    InvoiceKind,
    InvoiceStatus,
)
from app.core.tenancy import TenantContext
from app.models.money import OrderAdvance
from app.models.payments import Invoice, PaymentAllocation, PaymentReceived
from app.repositories.payments import PaymentLookups, PaymentRepositories
from app.schemas.advances import (
    AdvanceApply,
    AdvanceApplyResult,
    AdvanceDetail,
    AdvanceTotalRead,
    LinkedLcRead,
    OrderMoney,
    ReceivableRead,
)
from app.schemas.money import AdvanceRead, AdvanceRelease
from app.schemas.pagination import Page
from app.schemas.payments import AllocateLine, AllocationRead
from app.services.money_support import advance_read, advance_status, payment_status
from app.services.payment_service import PaymentService
from app.services.payments.money import fits_minor_unit, fmt
from app.services.payments_support import (
    INVOICE,
    PAYMENT,
    allocation_read,
    invoice_read,
    tenant_today,
)


def _error(key: str, error: type[ConflictError | UnprocessableError], **params: str) -> Exception:
    return error(copy.MONEY[key].format(**params), details={"code": key})


class AdvanceService:
    def __init__(
        self,
        ctx: TenantContext,
        repos: PaymentRepositories,
        lookups: PaymentLookups,
        payments: PaymentService | None,
        *,
        amounts_visible: bool,
    ) -> None:
        self._ctx = ctx
        self._r = repos
        self._l = lookups
        self._payments = payments
        self._visible = amounts_visible

    @property
    def _writer(self) -> PaymentService:
        assert self._payments is not None, "writes need the payment service"
        return self._payments

    async def _locked(
        self, advance_id: uuid.UUID, expected_version: int | None
    ) -> tuple[PaymentReceived, OrderAdvance]:
        """The receipt and the advance under row locks (receipt first), version checked."""
        found = await self._r.advances.get_one(advance_id)
        if found is None:
            raise NotFoundError(copy.MONEY["advance_not_found"])
        payment = await self._r.payments.get_one(found.payment_id, lock=True)
        advance = await self._r.advances.get_one(advance_id, lock=True)
        assert payment is not None  # FK RESTRICT
        assert advance is not None
        if expected_version is not None:
            ensure_version(expected_version, advance.version)
        return payment, advance

    # ================================================================ apply

    async def apply(
        self, advance_id: uuid.UUID, data: AdvanceApply, *, expected_version: int | None
    ) -> AdvanceApplyResult:
        payment, advance = await self._locked(advance_id, None)
        if advance.status == AdvanceStatus.RELEASED.value:
            raise _error("advance_released", ConflictError)
        if expected_version is not None:
            ensure_version(expected_version, advance.version)
        left = advance.amount - advance.applied_amount
        if left <= 0:
            raise _error("advance_nothing_left", ConflictError)
        for line in data.lines:
            if not fits_minor_unit(line.amount, advance.currency):
                raise UnprocessableError(
                    copy.PAYMENTS["allocation_currency"].format(currency=advance.currency),
                    details={"code": "allocation_currency"},
                )
        total = sum((line.amount for line in data.lines), Decimal(0))
        if total > left:
            raise _error(
                "advance_exceeds_left", UnprocessableError, left=fmt(left, advance.currency)
            )
        invoices = await self._r.invoices.lock_many([line.invoice_id for line in data.lines])
        if any(line.invoice_id not in invoices for line in data.lines):
            raise NotFoundError(copy.PAYMENTS["invoice_not_found"])
        for line in data.lines:
            invoice = invoices[line.invoice_id]
            if invoice.kind != InvoiceKind.COMMERCIAL.value:
                raise _error("advance_needs_commercial", ConflictError, invoice=invoice.ref or "")
            if invoice.sales_order_id != advance.sales_order_id:
                raise _error("advance_other_order", ConflictError, invoice=invoice.ref or "")
        planned = [
            await self._writer.plan_line(
                payment,
                invoices[line.invoice_id],
                AllocateLine(
                    invoice_id=line.invoice_id,
                    amount=line.amount,
                    bank_charges=line.bank_charges,
                    fx_rate_id=line.fx_rate_id,
                ),
            )
            for line in data.lines
        ]
        tenant = await self._writer.tenant()
        today = tenant_today(tenant)
        pairs: builtins.list[tuple[PaymentAllocation, Invoice]] = []
        for line, (invoice_amount, rate) in zip(data.lines, planned, strict=True):
            invoice = invoices[line.invoice_id]
            allocation = await self._r.allocations.add(
                PaymentAllocation(
                    tenant_id=self._ctx.tenant_id,
                    payment_id=payment.id,
                    invoice_id=invoice.id,
                    advance_id=advance.id,
                    amount=line.amount,
                    invoice_amount=invoice_amount,
                    bank_charges=line.bank_charges,
                    fx_rate=rate.rate if rate else None,
                    fx_rate_date=rate.rate_date if rate else None,
                    fx_rate_id=rate.id if rate else None,
                    method=AllocationMethod.CONFIRMED.value,
                    reasons=[],
                    created_by=self._ctx.actor_id,
                    updated_by=self._ctx.actor_id,
                )
            )
            await self._writer.settle(invoice, invoice_amount + line.bank_charges, payment, tenant)
            pairs.append((allocation, invoice))
        applied_before = advance.applied_amount
        advance.applied_amount += total
        advance.status = advance_status(advance).value
        advance.version += 1
        advance.updated_by = self._ctx.actor_id
        payment.version += 1
        payment.updated_by = self._ctx.actor_id
        await self._r.payments.flush()
        realisation_ids = await self._writer.realisation.start(tenant, payment, pairs)
        for shipment_id in {i.shipment_id for _, i in pairs if i.shipment_id is not None}:
            await self._writer.signals.refresh(shipment_id, today)
        orders = await self._r.advances.order_refs([advance.sales_order_id])
        refs = ", ".join(i.ref or "" for _, i in pairs)
        await self._l.audit.record(
            self._ctx,
            action=AuditAction.UPDATE,
            subject_type=PAYMENT,
            subject_id=payment.id,
            summary=f"{fmt(total, advance.currency)} of the advance for "
            f"{orders.get(advance.sales_order_id, '')} applied to {refs}",
            changes={
                "allocations": [str(a.id) for a, _ in pairs],
                "advance_applied_amount": {
                    "from": f"{applied_before:f}",
                    "to": f"{advance.applied_amount:f}",
                },
                "advance_id": str(advance.id),
            },
        )
        for allocation, invoice in pairs:
            await self._l.audit.record(
                self._ctx,
                action=AuditAction.UPDATE,
                subject_type=INVOICE,
                subject_id=invoice.id,
                summary=f"Advance of {fmt(allocation.amount, advance.currency)} applied",
                changes={"allocations": [str(allocation.id)]},
            )
        await self._l.events.append(
            self._ctx,
            type="advance.applied",
            subject_type=PAYMENT,
            subject_id=payment.id,
            payload={
                "label": copy.PAYMENT_EVENTS["advance.applied"],
                "advance_id": str(advance.id),
                "invoices": [i.ref for _, i in pairs],
            },
        )
        for _, invoice in pairs:
            await self._r.invoices.refresh(invoice)
        names = await self._r.invoices.party_names(list({i.customer_id for _, i in pairs}))
        return AdvanceApplyResult(
            advance=await self.get(advance.id),
            invoices=[
                invoice_read(i, customer_name=names.get(i.customer_id), today=today, visible=True)
                for _, i in pairs
            ],
            realisation_ids=realisation_ids,
        )

    # ================================================================ undo, release

    async def undo_application(
        self,
        advance_id: uuid.UUID,
        allocation_id: uuid.UUID,
        *,
        expected_version: int,
        reason: str | None,
    ) -> AdvanceDetail:
        payment, advance = await self._locked(advance_id, expected_version)
        allocation = await self._r.advances.application(advance.id, allocation_id, lock=True)
        if allocation is None:
            raise NotFoundError(copy.MONEY["application_not_found"])
        await self._writer.reverse(payment, allocation, advance=advance, reason=reason)
        return await self.get(advance.id)

    async def release(
        self, advance_id: uuid.UUID, data: AdvanceRelease, *, expected_version: int
    ) -> AdvanceDetail:
        """Give the advance back to its receipt (nothing applied) and reopen the proforma it
        settled; the row stays, released, with who, when and why."""
        payment, advance = await self._locked(advance_id, None)
        if advance.status == AdvanceStatus.RELEASED.value:
            raise _error("advance_released", ConflictError)
        ensure_version(expected_version, advance.version)
        if advance.applied_amount > 0:
            raise _error("advance_applied", ConflictError)
        tenant = await self._writer.tenant()
        amount = fmt(advance.amount, advance.currency)
        if advance.proforma_invoice_id is not None:
            proforma = await self._r.invoices.get_one(advance.proforma_invoice_id, lock=True)
            assert proforma is not None  # FK RESTRICT
            before = proforma.status
            await self._writer.settle(proforma, -advance.amount, payment, tenant)
            await self._writer.signals.refresh(proforma.shipment_id, tenant_today(tenant))
            await self._l.audit.record(
                self._ctx,
                action=AuditAction.UPDATE,
                subject_type=INVOICE,
                subject_id=proforma.id,
                summary=f"Advance of {amount} released: {data.reason}"[:300],
                changes={"status": {"from": before, "to": proforma.status}}
                if before != proforma.status
                else {},
            )
        allocated_before = payment.allocated_amount
        payment.allocated_amount -= advance.amount
        payment.status = payment_status(payment).value
        payment.version += 1
        payment.updated_by = self._ctx.actor_id
        advance.status = AdvanceStatus.RELEASED.value
        advance.released_at = clock.now()
        advance.released_by = self._ctx.actor_id
        advance.release_reason = data.reason
        advance.version += 1
        advance.updated_by = self._ctx.actor_id
        await self._r.payments.flush()
        await self._l.audit.record(
            self._ctx,
            action=AuditAction.UPDATE,
            subject_type=PAYMENT,
            subject_id=payment.id,
            summary=f"Advance of {amount} released: {data.reason}"[:300],
            changes={
                "advance_id": str(advance.id),
                "allocated_amount": {
                    "from": f"{allocated_before:f}",
                    "to": f"{payment.allocated_amount:f}",
                },
                "release_reason": {"from": None, "to": data.reason},
            },
        )
        await self._l.events.append(
            self._ctx,
            type="advance.released",
            subject_type=PAYMENT,
            subject_id=payment.id,
            payload={
                "label": copy.PAYMENT_EVENTS["advance.released"],
                "advance_id": str(advance.id),
            },
        )
        return await self.get(advance.id)

    # ================================================================ reads

    async def _reads(self, advances: Sequence[OrderAdvance]) -> builtins.list[AdvanceRead]:
        if not advances:
            return []
        orders = await self._r.advances.order_refs(list({a.sales_order_id for a in advances}))
        names = await self._r.invoices.party_names(list({a.customer_id for a in advances}))
        refs = await self._r.invoices.refs(
            [a.proforma_invoice_id for a in advances if a.proforma_invoice_id is not None]
        )
        return [
            advance_read(
                a, order_refs=orders, names=names, invoice_refs=refs, visible=self._visible
            )
            for a in advances
        ]

    async def get(self, advance_id: uuid.UUID) -> AdvanceDetail:
        advance = await self._r.advances.get_one(advance_id)
        if advance is None:
            raise NotFoundError(copy.MONEY["advance_not_found"])
        await self._r.advances.refresh(advance)
        (base,) = await self._reads([advance])
        live: builtins.list[AllocationRead] = []
        undone: builtins.list[AllocationRead] = []
        if self._visible:
            rows = await self._r.advances.applications([advance.id])
            gone = await self._r.advances.applications([advance.id], reversed_=True)
            refs = await self._r.invoices.refs([a.invoice_id for a in (*rows, *gone)])
            live = [
                allocation_read(a, payment_currency=advance.currency, invoices=refs) for a in rows
            ]
            undone = [
                allocation_read(a, payment_currency=advance.currency, invoices=refs) for a in gone
            ]
        return AdvanceDetail(**base.model_dump(), applications=live, reversed_applications=undone)

    async def list(
        self,
        *,
        sales_order_id: uuid.UUID | None,
        customer_id: uuid.UUID | None,
        statuses: Sequence[AdvanceStatus] | None,
        currency: str | None,
        cursor: str | None,
        limit: int | None,
    ) -> Page[AdvanceRead]:
        rows, next_cursor = await self._r.advances.search(
            sales_order_id=sales_order_id,
            customer_id=customer_id,
            statuses=[s.value for s in statuses] if statuses else None,
            currency=currency,
            cursor=cursor,
            limit=limit,
        )
        return Page(items=await self._reads(rows), next_cursor=next_cursor)

    async def order_money(self, sales_order_id: uuid.UUID) -> OrderMoney:
        """SO-02f: what the order is worth, what is invoiced, the advances and what is owed."""
        so = await self._l.sales_orders.get_one(sales_order_id)
        if so is None:
            raise NotFoundError(copy.PAYMENTS["sales_order_not_found"])
        tenant = await self._l.tenants.get(self._ctx.tenant_id)
        today = tenant_today(tenant)
        invoices = await self._r.advances.order_invoices(so.id)
        advances = await self._r.advances.for_order(so.id)
        totals = await self._r.advances.order_totals(so.id)
        lcs = await self._r.advances.order_letters_of_credit(so.id)
        names = await self._r.invoices.party_names([so.customer_id])
        visible = self._visible

        def amount(value: Decimal | None) -> Decimal | None:
            return value if visible else None

        reads = [
            invoice_read(i, customer_name=names.get(i.customer_id), today=today, visible=visible)
            for i in invoices
        ]
        commercial = [i for i in invoices if i.kind == InvoiceKind.COMMERCIAL.value]
        issued = [i for i in commercial if InvoiceStatus(i.status) in ISSUED_INVOICE_STATUSES]
        invoiced = sum((i.total_amount for i in issued), Decimal(0))
        outstanding: dict[str, Decimal] = defaultdict(Decimal)
        for i in commercial:
            if InvoiceStatus(i.status) in OPEN_INVOICE_STATUSES:
                outstanding[i.currency] += i.outstanding_amount
        remaining = {t.currency: t.received - t.applied for t in totals}
        currencies = sorted({*outstanding, *(c for c, v in remaining.items() if v)})
        return OrderMoney(
            sales_order_id=so.id,
            ref=so.ref,
            status=so.status,
            customer_id=so.customer_id,
            customer_name=names.get(so.customer_id),
            currency=so.currency,
            amounts_visible=visible,
            order_total=amount(so.total_amount),
            advance_requested=amount(so.advance_amount),
            invoiced=amount(invoiced),
            to_invoice=amount(
                max(so.total_amount - invoiced, Decimal(0)) if so.total_amount is not None else None
            ),
            proformas=[
                r for r, i in zip(reads, invoices, strict=True) if i.kind == InvoiceKind.PROFORMA
            ],
            invoices=[
                r for r, i in zip(reads, invoices, strict=True) if i.kind == InvoiceKind.COMMERCIAL
            ],
            advances=await self._reads(advances),
            advance_totals=[
                AdvanceTotalRead(
                    currency=t.currency,
                    received=amount(t.received),
                    applied=amount(t.applied),
                    remaining=amount(t.received - t.applied),
                    count=t.count,
                )
                for t in totals
            ],
            receivable=[
                ReceivableRead(
                    currency=c,
                    outstanding=amount(outstanding.get(c, Decimal(0))),
                    advances_remaining=amount(remaining.get(c, Decimal(0))),
                    net=amount(outstanding.get(c, Decimal(0)) - remaining.get(c, Decimal(0))),
                )
                for c in currencies
            ],
            letters_of_credit=[
                LinkedLcRead(id=lc.id, lc_number=lc.lc_number, status=lc.status) for lc in lcs
            ],
        )
