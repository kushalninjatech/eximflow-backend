"""Inward remittances (India: IRMs) and their mapping to invoices and shipping bills (RLS-02,
RLS-03; ADR 0104).

A remittance message records no money (payments do); mapping it says which shipping bills and
invoices the realisation certificate will cover. The tenant's country pack defines the message
(name, reference and bank-code shapes, purpose codes); a pack without one has no remittances.
Nothing is sent to a bank or a government system.
"""

from __future__ import annotations

import builtins
import uuid
from collections.abc import Sequence
from decimal import Decimal

from app.core import clock, copy
from app.core.constants import AuditAction
from app.core.exceptions import ConflictError, NotFoundError, UnprocessableError
from app.core.http import ensure_version
from app.core.payment_constants import (
    ISSUED_INVOICE_STATUSES,
    InvoiceStatus,
    RemittanceStatus,
)
from app.core.subjects import SubjectType
from app.core.tenancy import TenantContext
from app.models.payments import Invoice, InwardRemittance, RemittanceAllocation
from app.packs.base import CountryPack, RemittanceScheme
from app.packs.registry import get_pack
from app.repositories.payments import PaymentLookups, PaymentRepositories
from app.schemas.pagination import Page
from app.schemas.payments import (
    RemittanceAllocate,
    RemittanceAllocationRead,
    RemittanceCreate,
    RemittanceDetail,
    RemittanceLine,
    RemittanceRead,
)
from app.services.payments.money import fits_minor_unit, fmt
from app.services.payments.shipping_bills import ShippingBillDirectory, single
from app.services.payments_support import balance_of, pack_for
from app.services.realisation_service import RealisationService

SUBJECT = SubjectType.INWARD_REMITTANCE.value


def _unprocessable(key: str, **params: str) -> UnprocessableError:
    return UnprocessableError(copy.PAYMENTS[key].format(**params), details={"code": key})


def _status(r: InwardRemittance) -> RemittanceStatus:
    if r.allocated_amount == 0:
        return RemittanceStatus.UNALLOCATED
    if r.allocated_amount == r.amount:
        return RemittanceStatus.ALLOCATED
    return RemittanceStatus.PARTIALLY_ALLOCATED


class RemittanceService:
    def __init__(
        self,
        ctx: TenantContext,
        repos: PaymentRepositories,
        lookups: PaymentLookups,
        realisation: RealisationService,
        shipping_bills: ShippingBillDirectory,
    ) -> None:
        self._ctx = ctx
        self._r = repos
        self._l = lookups
        self._realisation = realisation
        self._shipping_bills = shipping_bills

    async def _pack(self) -> tuple[CountryPack, RemittanceScheme]:
        pack = pack_for(await self._l.tenants.get(self._ctx.tenant_id))
        if pack.remittance is None:
            raise _unprocessable("remittances_not_in_pack")
        return pack, pack.remittance

    # ================================================================ record

    async def create(self, data: RemittanceCreate) -> RemittanceDetail:
        pack, scheme = await self._pack()
        reference = " ".join(data.reference.split())
        if not scheme.reference_pattern.fullmatch(reference):
            raise _unprocessable("remittance_reference_format", label=scheme.reference_label)
        if data.bank_code is not None and not scheme.bank_code_pattern.fullmatch(data.bank_code):
            raise _unprocessable("remittance_bank_code_format", label=scheme.bank_code_label)
        if data.branch_code is not None and not scheme.branch_code_pattern.fullmatch(
            data.branch_code
        ):
            raise _unprocessable("remittance_branch_code_format", label=scheme.branch_code_label)
        if data.purpose_code is not None and not scheme.purpose_pattern.fullmatch(
            data.purpose_code
        ):
            raise _unprocessable("remittance_purpose_format")
        if not fits_minor_unit(data.amount, data.currency):
            raise _unprocessable("amount_precision", currency=data.currency)
        if data.payment_id is not None:
            payment = await self._r.payments.get_one(data.payment_id)
            if payment is None:
                raise NotFoundError(copy.PAYMENTS["payment_not_found"])
            if payment.currency != data.currency:
                raise _unprocessable("remittance_payment_currency")
        if (
            data.customer_id is not None
            and await self._l.parties.get_live(data.customer_id) is None
        ):
            raise _unprocessable("payer_not_found")
        if await self._r.remittances.by_reference(reference) is not None:
            raise ConflictError(
                copy.PAYMENTS["duplicate_remittance"], details={"code": "duplicate_remittance"}
            )
        remittance = await self._r.remittances.add(
            InwardRemittance(
                tenant_id=self._ctx.tenant_id,
                pack_code=pack.code,
                reference=reference,
                issue_date=data.issue_date,
                remittance_date=data.remittance_date,
                currency=data.currency,
                amount=data.amount,
                allocated_amount=Decimal(0),
                status=RemittanceStatus.UNALLOCATED.value,
                purpose_code=data.purpose_code,
                remitter_name=data.remitter_name,
                remitter_country=data.remitter_country,
                bank_code=data.bank_code,
                branch_code=data.branch_code,
                payment_id=data.payment_id,
                customer_id=data.customer_id,
                notes=data.notes,
                created_by=self._ctx.actor_id,
                updated_by=self._ctx.actor_id,
            )
        )
        await self._l.audit.record(
            self._ctx,
            action=AuditAction.CREATE,
            subject_type=SUBJECT,
            subject_id=remittance.id,
            summary=f"{scheme.short_name} {reference} for {fmt(data.amount, data.currency)}",
        )
        await self._l.events.append(
            self._ctx,
            type="remittance.recorded",
            subject_type=SUBJECT,
            subject_id=remittance.id,
            payload={"reference": reference, "label": copy.PAYMENT_EVENTS["remittance.recorded"]},
        )
        return await self.get(remittance.id)

    # ================================================================ read

    async def get(self, remittance_id: uuid.UUID) -> RemittanceDetail:
        remittance = await self._r.remittances.get_one(remittance_id)
        if remittance is None:
            raise NotFoundError(copy.PAYMENTS["remittance_not_found"])
        await self._r.remittances.refresh(remittance)
        rows = await self._r.remittance_allocations.for_remittance(remittance.id)
        refs = await self._r.invoices.refs([a.invoice_id for a in rows if a.invoice_id])
        reads = [self._allocation_read(a, remittance, refs) for a in rows]
        return RemittanceDetail(
            **self._read(remittance).model_dump(),
            allocations=[a for a in reads if a.reversed_at is None],
            reversed_allocations=[a for a in reads if a.reversed_at is not None],
        )

    async def list(
        self,
        *,
        statuses: Sequence[RemittanceStatus] | None,
        customer_id: uuid.UUID | None,
        payment_id: uuid.UUID | None,
        q: str | None,
        cursor: str | None,
        limit: int | None,
    ) -> Page[RemittanceRead]:
        rows, next_cursor = await self._r.remittances.search(
            statuses=[s.value for s in statuses] if statuses else None,
            customer_id=customer_id,
            payment_id=payment_id,
            q=q,
            cursor=cursor,
            limit=limit,
        )
        return Page(items=[self._read(r) for r in rows], next_cursor=next_cursor)

    def _read(self, r: InwardRemittance) -> RemittanceRead:
        scheme = get_pack(r.pack_code).remittance
        purpose = scheme.purpose(r.purpose_code) if scheme and r.purpose_code else None
        return RemittanceRead(
            id=r.id,
            pack_code=r.pack_code,
            scheme=scheme.short_name if scheme else r.pack_code,
            reference_label=scheme.reference_label if scheme else "Reference",
            reference=r.reference,
            issue_date=r.issue_date,
            remittance_date=r.remittance_date,
            currency=r.currency,
            amount=r.amount,
            allocated_amount=r.allocated_amount,
            available_amount=r.amount - r.allocated_amount,
            status=RemittanceStatus(r.status),
            status_label=copy.REMITTANCE_STATUS_LABELS[r.status],
            purpose_code=r.purpose_code,
            purpose_label=purpose.name if purpose else None,
            certificate_eligible=bool(scheme and scheme.certificate_eligible(r.purpose_code)),
            remitter_name=r.remitter_name,
            remitter_country=r.remitter_country,
            bank_code=r.bank_code,
            branch_code=r.branch_code,
            payment_id=r.payment_id,
            customer_id=r.customer_id,
            notes=r.notes,
            created_at=r.created_at,
            version=r.version,
        )

    @staticmethod
    def _allocation_read(
        a: RemittanceAllocation,
        r: InwardRemittance,
        refs: dict[uuid.UUID, tuple[str | None, str]],
    ) -> RemittanceAllocationRead:
        return RemittanceAllocationRead(
            id=a.id,
            remittance_id=a.remittance_id,
            amount=a.amount,
            currency=r.currency,
            invoice_id=a.invoice_id,
            invoice_ref=refs.get(a.invoice_id, (None, ""))[0] if a.invoice_id else None,
            shipment_id=a.shipment_id,
            customs_declaration_id=a.customs_declaration_id,
            declaration_ref=a.declaration_ref,
            declaration_date=a.declaration_date,
            port_code=a.port_code,
            created_at=a.created_at,
            reversed_at=a.reversed_at,
            reversed_by=a.reversed_by,
            reversal_reason=a.reversal_reason,
        )

    # ================================================================ map

    async def allocate(
        self, remittance_id: uuid.UUID, data: RemittanceAllocate, *, expected_version: int
    ) -> RemittanceDetail:
        remittance = await self._r.remittances.get_one(remittance_id, lock=True)
        if remittance is None:
            raise NotFoundError(copy.PAYMENTS["remittance_not_found"])
        ensure_version(expected_version, remittance.version)
        currency = remittance.currency
        for line in data.lines:
            if not fits_minor_unit(line.amount, currency):
                raise _unprocessable("amount_precision", currency=currency)
        available = remittance.amount - remittance.allocated_amount
        total = sum((line.amount for line in data.lines), Decimal(0))
        if total > available:
            raise _unprocessable("remittance_exceeds_available", available=fmt(available, currency))
        invoice_ids = sorted({line.invoice_id for line in data.lines if line.invoice_id})
        invoices = await self._r.invoices.lock_many(invoice_ids)
        if len(invoices) != len(invoice_ids):
            raise NotFoundError(copy.PAYMENTS["invoice_not_found"])
        mapped = await self._r.remittance_allocations.mapped_to_invoices(invoice_ids)
        adding: dict[uuid.UUID, Decimal] = {}
        rows: builtins.list[RemittanceAllocation] = []
        for line in data.lines:
            invoice = invoices[line.invoice_id] if line.invoice_id else None
            if invoice is not None:
                self._check_invoice(invoice, currency, line, mapped, adding)
            rows.append(await self._row(remittance, line, invoice))
        remittance.allocated_amount += total
        remittance.status = _status(remittance).value
        remittance.version += 1
        remittance.updated_by = self._ctx.actor_id
        await self._r.remittances.flush()
        for row in rows:
            if row.invoice_id is not None and row.declaration_ref is not None:
                await self._realisation.fill_declaration(
                    row.invoice_id,
                    row.declaration_ref,
                    row.declaration_date,
                    row.customs_declaration_id,
                )
        targets = ", ".join(
            filter(None, (self._label(r, invoices.get(r.invoice_id) if r.invoice_id else None)
                          for r in rows))
        )  # fmt: skip
        await self._l.audit.record(
            self._ctx,
            action=AuditAction.UPDATE,
            subject_type=SUBJECT,
            subject_id=remittance.id,
            summary=f"{fmt(total, currency)} of {remittance.reference} mapped to {targets}"[:300],
            changes={"allocations": [str(r.id) for r in rows]},
        )
        await self._l.events.append(
            self._ctx,
            type="remittance.allocated",
            subject_type=SUBJECT,
            subject_id=remittance.id,
            payload={"label": copy.PAYMENT_EVENTS["remittance.allocated"]},
        )
        return await self.get(remittance.id)

    @staticmethod
    def _label(row: RemittanceAllocation, invoice: Invoice | None) -> str:
        parts = [(invoice.ref or "") if invoice else "", row.declaration_ref or ""]
        return " / ".join(p for p in parts if p)

    def _check_invoice(
        self,
        invoice: Invoice,
        currency: str,
        line: RemittanceLine,
        mapped: dict[uuid.UUID, Decimal],
        adding: dict[uuid.UUID, Decimal],
    ) -> None:
        ref = invoice.ref or ""
        if InvoiceStatus(invoice.status) not in ISSUED_INVOICE_STATUSES:
            raise _unprocessable("remittance_invoice_not_issued", invoice=ref)
        if invoice.currency != currency:
            raise _unprocessable("remittance_currency", invoice=ref, currency=invoice.currency)
        so_far = mapped.get(invoice.id, Decimal(0)) + adding.get(invoice.id, Decimal(0))
        if so_far + line.amount > balance_of(invoice).adjusted:
            raise _unprocessable("remittance_exceeds_invoice", invoice=ref)
        adding[invoice.id] = adding.get(invoice.id, Decimal(0)) + line.amount

    async def _row(
        self, remittance: InwardRemittance, line: RemittanceLine, invoice: Invoice | None
    ) -> RemittanceAllocation:
        """The mapping row. A shipping bill named by id must be a live export declaration in
        customs; one named by number is linked to its customs record when exactly one matches.
        Either way it must belong to the invoice's shipment."""
        declaration_ref, declaration_date, port = (
            line.declaration_ref,
            line.declaration_date,
            line.port_code,
        )
        shipment_id = invoice.shipment_id if invoice else None
        bill = None
        if line.customs_declaration_id is not None:
            bill = await self._shipping_bills.get(line.customs_declaration_id)
            if bill is None:
                raise _unprocessable("declaration_not_found")
        elif declaration_ref is not None:
            bill = single(await self._shipping_bills.find(declaration_ref, declaration_date))
            if bill is not None and shipment_id is not None and bill.shipment_id != shipment_id:
                bill = None  # the same number on another shipment: keep the text only
        if bill is not None:
            if shipment_id is not None and bill.shipment_id != shipment_id:
                raise _unprocessable("declaration_other_shipment")
            declaration_ref = declaration_ref or bill.number
            declaration_date = declaration_date or bill.filed_on
            port = port or bill.port_code
            shipment_id = bill.shipment_id
        return await self._r.remittance_allocations.add(
            RemittanceAllocation(
                tenant_id=self._ctx.tenant_id,
                remittance_id=remittance.id,
                invoice_id=invoice.id if invoice else None,
                shipment_id=shipment_id,
                customs_declaration_id=bill.id if bill is not None else None,
                declaration_ref=declaration_ref,
                declaration_date=declaration_date,
                port_code=port,
                amount=line.amount,
                created_by=self._ctx.actor_id,
                updated_by=self._ctx.actor_id,
            )
        )

    async def undo(
        self,
        remittance_id: uuid.UUID,
        allocation_id: uuid.UUID,
        *,
        expected_version: int,
        reason: str | None,
    ) -> RemittanceDetail:
        remittance = await self._r.remittances.get_one(remittance_id, lock=True)
        if remittance is None:
            raise NotFoundError(copy.PAYMENTS["remittance_not_found"])
        ensure_version(expected_version, remittance.version)
        row = await self._r.remittance_allocations.get_one(remittance.id, allocation_id)
        if row is None:
            raise NotFoundError(copy.PAYMENTS["remittance_allocation_not_found"])
        if row.reversed_at is not None:
            raise ConflictError(
                copy.PAYMENTS["remittance_allocation_reversed"],
                details={"code": "remittance_allocation_reversed"},
            )
        row.reversed_at = clock.now()
        row.reversed_by = self._ctx.actor_id
        row.reversal_reason = reason
        row.updated_by = self._ctx.actor_id
        remittance.allocated_amount -= row.amount
        remittance.status = _status(remittance).value
        remittance.version += 1
        remittance.updated_by = self._ctx.actor_id
        await self._r.remittances.flush()
        await self._l.audit.record(
            self._ctx,
            action=AuditAction.UPDATE,
            subject_type=SUBJECT,
            subject_id=remittance.id,
            summary=f"Mapping of {fmt(row.amount, remittance.currency)} undone"
            + (f": {reason}" if reason else ""),
            changes={"allocations": {"from": str(row.id), "to": None}},
        )
        await self._l.events.append(
            self._ctx,
            type="remittance.allocation_reversed",
            subject_type=SUBJECT,
            subject_id=remittance.id,
            payload={"label": copy.PAYMENT_EVENTS["remittance.allocation_reversed"]},
        )
        return await self.get(remittance.id)
