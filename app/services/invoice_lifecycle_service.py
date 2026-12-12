"""An invoice's life after it is created (INV-02, INV-03; ADR 0102): editing a draft, finalising
it (number, lock, collections), cancelling it with a reason, and the credit and debit notes that
adjust what the buyer owes.

Every change keeps the invoice's balance exact (`payments/balance.py`, the same invariant the
database CHECKs) and follows the payments module's rules: an audit entry and a domain event per
write, the shipment told through `ShipmentSignals` (never written here), money hidden from people
without `finance:read` on reads.
"""

from __future__ import annotations

import uuid
from datetime import date, timedelta
from decimal import Decimal
from typing import Any

from app.core import clock, copy
from app.core.constants import AuditAction
from app.core.exceptions import ConflictError, NotFoundError, UnprocessableError
from app.core.http import ensure_version
from app.core.payment_constants import (
    InvoiceKind,
    InvoiceNoteKind,
    InvoiceNoteStatus,
    InvoiceStatus,
    InvoiceTransition,
)
from app.core.subjects import SubjectType
from app.core.tenancy import TenantContext
from app.models.orders import SalesOrder
from app.models.payments import Invoice, InvoiceNote
from app.models.tenant import Tenant
from app.repositories.payments import PaymentLookups, PaymentRepositories
from app.schemas.pagination import Page
from app.schemas.payments import (
    InvoiceDetail,
    InvoiceFinalize,
    InvoiceNoteCreate,
    InvoiceNoteRead,
    InvoiceNoteUpdate,
    InvoiceTransitionRequest,
    InvoiceUpdate,
)
from app.services.money_support import stamp_booked_rate
from app.services.numbering_service import NumberingService
from app.services.payments.balance import Balance
from app.services.payments.money import fits_minor_unit, fmt
from app.services.payments_support import (
    INVOICE,
    ShipmentSignals,
    balance_of,
    note_read,
    rebalance,
    schedule_collection,
    settlement_changed,
    tenant_today,
)
from app.services.receivables_service import ReceivablesService
from app.services.record_support import jsonable
from app.services.screening.service import PartyScreeningService

NOTE = SubjectType.INVOICE_NOTE.value
_NOTE_SERIES = {InvoiceNoteKind.CREDIT: "credit_note", InvoiceNoteKind.DEBIT: "debit_note"}


def _conflict(key: str, **params: str) -> ConflictError:
    return ConflictError(copy.PAYMENTS[key].format(**params), details={"code": key})


def _unprocessable(key: str, **params: str) -> UnprocessableError:
    return UnprocessableError(copy.PAYMENTS[key].format(**params), details={"code": key})


class InvoiceLifecycleService:
    def __init__(
        self,
        ctx: TenantContext,
        repos: PaymentRepositories,
        lookups: PaymentLookups,
        numbering: NumberingService,
        receivables: ReceivablesService,
        signals: ShipmentSignals,
    ) -> None:
        self._ctx = ctx
        self._r = repos
        self._l = lookups
        self._numbering = numbering
        self._receivables = receivables
        self._signals = signals

    async def _tenant(self) -> Tenant | None:
        return await self._l.tenants.get(self._ctx.tenant_id)

    async def _locked(self, invoice_id: uuid.UUID, expected_version: int | None) -> Invoice:
        invoice = await self._r.invoices.get_one(invoice_id, lock=True)
        if invoice is None:
            raise NotFoundError(copy.PAYMENTS["invoice_not_found"])
        if expected_version is not None:
            ensure_version(expected_version, invoice.version)
        return invoice

    async def _order(self, invoice: Invoice) -> SalesOrder:
        assert invoice.sales_order_id is not None  # invoices are raised from orders
        so = await self._l.sales_orders.get_one(invoice.sales_order_id, lock=True)
        if so is None:
            raise NotFoundError(copy.PAYMENTS["sales_order_not_found"])
        return so

    def _touch(self, invoice: Invoice) -> None:
        invoice.version += 1
        invoice.updated_by = self._ctx.actor_id

    async def _event(self, invoice: Invoice, event: str, **payload: Any) -> None:
        await self._l.events.append(
            self._ctx,
            type=event,
            subject_type=INVOICE,
            subject_id=invoice.id,
            payload={"ref": invoice.ref, "label": copy.PAYMENT_EVENTS[event], **payload},
        )

    async def _declaration_amendment(
        self,
        invoice: Invoice,
        event_id: uuid.UUID | None,
        *,
        target_shipment: uuid.UUID | None = None,
    ) -> uuid.UUID | None:
        """#650: a draft export commercial invoice of a shipment whose export declaration is
        filed changes only by citing an amendment recorded since its last change. Moving it onto
        such a shipment counts too. None when it isn't locked (a cited id is then ignored)."""
        from app.services.declaration_lock import (
            check_amendment,
            lock_for_invoice,
            lock_for_shipment,
            lockable,
        )

        db = self._r.invoices.db
        lock = await lock_for_invoice(db, invoice)
        moving = target_shipment is not None and target_shipment != invoice.shipment_id
        if lock is None and moving and lockable(invoice, shipment_id=target_shipment):
            assert target_shipment is not None
            lock = await lock_for_shipment(db, target_shipment)
        if lock is None:
            return None
        event = await check_amendment(db, lock, event_id, after=invoice.updated_at)
        return event.id

    # ================================================================ drafts

    async def update(
        self, invoice_id: uuid.UUID, data: InvoiceUpdate, *, expected_version: int
    ) -> InvoiceDetail:
        """Edit a draft. An issued invoice is locked: its corrections are notes."""
        invoice = await self._locked(invoice_id, expected_version)
        if invoice.status != InvoiceStatus.DRAFT.value:
            raise _conflict("invoice_locked")
        amendment = await self._declaration_amendment(
            invoice,
            data.declaration_amendment_event_id,
            target_shipment=data.shipment_id if "shipment_id" in data.model_fields_set else None,
        )
        so = await self._order(invoice)
        sent = data.model_fields_set
        changes: dict[str, Any] = {}

        def put(field: str, value: object) -> None:
            before = getattr(invoice, field)
            if before != value:
                changes[field] = {"from": jsonable(before), "to": jsonable(value)}
                setattr(invoice, field, value)

        if "shipment_id" in sent:
            if data.shipment_id is not None:
                await self._receivables.check_shipment(data.shipment_id, so)
            put("shipment_id", data.shipment_id)
        if "amount" in sent and data.amount is not None:
            await self._receivables.check_within_order(
                InvoiceKind(invoice.kind), so, data.amount, exclude=invoice.id
            )
            put("total_amount", data.amount)
            rebalance(invoice)
        issue = data.issue_date if "issue_date" in sent and data.issue_date else invoice.issue_date
        put("issue_date", issue)
        if "due_date" in sent and data.due_date is not None:
            put("payment_terms_days", None)
            put("due_date", data.due_date)
        elif "payment_terms_days" in sent and data.payment_terms_days is not None:
            put("payment_terms_days", data.payment_terms_days)
            put("due_date", issue + timedelta(days=data.payment_terms_days))
        elif "issue_date" in sent and invoice.payment_terms_days is not None:
            put("due_date", issue + timedelta(days=invoice.payment_terms_days))
        if invoice.due_date < invoice.issue_date:
            raise UnprocessableError("The due date can't be before the issue date.")
        if "buyer_reference" in sent:
            put("buyer_reference", data.buyer_reference)
        if "notes" in sent:
            put("notes", data.notes)
        # --- #53 invoice tax: a treatment of the seller pack on the (new) issue date (ADR 0281).
        if "tax_treatment_code" in sent:
            from app.services.invoice_tax.service import InvoiceTaxService

            tax = InvoiceTaxService.on(self._ctx, self._r.invoices.db)
            before = invoice.tax_treatment_code
            put("tax_treatment_code", await tax.checked_code(invoice, data.tax_treatment_code))
            if invoice.tax_treatment_code != before:
                await tax.change_event(invoice, before)
        if changes:
            amended: dict[str, Any] = {}
            if amendment is not None:  # --- #650: the amendment that allowed it
                amended = {"declaration_amendment_event_id": str(amendment)}
                changes["declaration_amendment_event_id"] = {"from": None, "to": str(amendment)}
            self._touch(invoice)
            await self._r.invoices.flush()
            await self._l.audit.record(
                self._ctx,
                action=AuditAction.UPDATE,
                subject_type=INVOICE,
                subject_id=invoice.id,
                summary=f"Draft invoice for {so.ref} changed",
                changes=changes,
            )
            await self._event(invoice, "invoice.updated", **amended)
        return await self._receivables.get(invoice.id)

    async def finalize(
        self, invoice_id: uuid.UUID, data: InvoiceFinalize, *, expected_version: int
    ) -> InvoiceDetail:
        """Number the draft, lock it and make it a receivable."""
        invoice = await self._locked(invoice_id, expected_version)
        if invoice.status == InvoiceStatus.CANCELLED.value:
            raise _conflict("invoice_cancelled")
        if invoice.status != InvoiceStatus.DRAFT.value:
            raise _conflict("invoice_not_draft")
        amendment = None
        if data.issue_date is not None and data.issue_date != invoice.issue_date:
            # --- #650: finalising under the drafted date doesn't change what was declared.
            amendment = await self._declaration_amendment(
                invoice, data.declaration_amendment_event_id
            )
        so = await self._order(invoice)
        kind = InvoiceKind(invoice.kind)
        self._receivables.invoiceable(kind, so)
        await self._receivables.check_within_order(
            kind, so, invoice.total_amount, exclude=invoice.id
        )
        if invoice.shipment_id is not None:
            await self._receivables.check_shipment(invoice.shipment_id, so)
        # Sanctions holds (ADR 0235): not while a party of the trade has an undecided match.
        await PartyScreeningService.on(self._ctx, self._r.invoices.db).ensure_invoice_clear(
            invoice.id,
            sales_order_id=invoice.sales_order_id,
            shipment_id=invoice.shipment_id,
            customer_id=invoice.customer_id,
        )
        if data.issue_date is not None and data.issue_date != invoice.issue_date:
            invoice.issue_date = data.issue_date
            if invoice.payment_terms_days is not None:
                invoice.due_date = data.issue_date + timedelta(days=invoice.payment_terms_days)
            if invoice.due_date < invoice.issue_date:
                raise UnprocessableError("The due date can't be before the issue date.")
        # --- #60 invoice tax: the treatment's conditions on the issue date, then its snapshot.
        from app.services.invoice_tax.checks import InvoiceTaxGate

        await InvoiceTaxGate(self._ctx, self._r.invoices.db).issue(
            invoice, taken_on=tenant_today(await self._tenant())
        )
        invoice.ref = await self._receivables.next_ref(
            kind, so, exclude=invoice.id, shipment=invoice.shipment_id
        )
        invoice.status = InvoiceStatus.OPEN.value
        invoice.finalized_at = clock.now()
        tenant = await self._tenant()
        # The rate it is booked at in the base currency (ADR 0123 §1).
        await stamp_booked_rate(invoice, tenant, self._r.fx_rates)
        self._touch(invoice)
        await self._r.invoices.flush()
        await schedule_collection(self._ctx, self._l, invoice, tenant)
        # --- #69 proof-of-export evidence task from the invoice's tax treatment (idempotent; the
        # `invoice.issued` hook covers invoices created issued).
        from app.services.invoice_tax.evidence import EvidenceTaskService

        await EvidenceTaskService.on(self._ctx, self._r.invoices.db).ensure(invoice)
        # --- end #69
        await self._l.audit.record(
            self._ctx,
            action=AuditAction.UPDATE,
            subject_type=INVOICE,
            subject_id=invoice.id,
            summary=f"Invoice {invoice.ref} issued from {so.ref}",
            changes={
                "status": {"from": InvoiceStatus.DRAFT.value, "to": invoice.status},
                "ref": {"from": None, "to": invoice.ref},
                **(
                    {"declaration_amendment_event_id": {"from": None, "to": str(amendment)}}
                    if amendment is not None
                    else {}
                ),
            },
        )
        await self._event(
            invoice,
            "invoice.issued",
            **({"declaration_amendment_event_id": str(amendment)} if amendment else {}),
        )
        await self._signals.tracks(invoice.shipment_id)
        return await self._receivables.get(invoice.id)

    async def transition(
        self, invoice_id: uuid.UUID, data: InvoiceTransitionRequest, *, expected_version: int
    ) -> InvoiceDetail:
        """Cancel with a reason. Refused while money or notes or remittances still point at it
        (undo or cancel those first: a cancelled invoice owes nothing and settles nothing)."""
        invoice = await self._locked(invoice_id, expected_version)
        assert data.to is InvoiceTransition.CANCELLED
        if invoice.status == InvoiceStatus.CANCELLED.value:
            raise _conflict("invoice_cancelled")
        if invoice.settled_amount > 0 or await self._r.allocations.live_count_for_invoice(
            invoice.id
        ):
            raise _conflict("invoice_has_allocations")
        if await self._r.notes.live_count(invoice.id):
            raise _conflict("invoice_has_notes")
        if await self._r.remittance_allocations.live_for_invoice(invoice.id):
            raise _conflict("invoice_has_remittances")
        before = invoice.status
        invoice.status = InvoiceStatus.CANCELLED.value
        invoice.cancel_reason = data.reason
        self._touch(invoice)
        await self._r.invoices.flush()
        await self._l.timers.cancel_for_subject(INVOICE, invoice.id)
        label = invoice.ref or copy.INVOICE_STATUS_LABELS["draft"]
        await self._l.audit.record(
            self._ctx,
            action=AuditAction.UPDATE,
            subject_type=INVOICE,
            subject_id=invoice.id,
            summary=f"Invoice {label} cancelled: {data.reason}"[:300],
            changes={
                "status": {"from": before, "to": invoice.status},
                "cancel_reason": {"from": None, "to": data.reason},
            },
        )
        await self._event(invoice, "invoice.cancelled", reason=data.reason)
        if before != InvoiceStatus.DRAFT.value:
            await self._signals.refresh(invoice.shipment_id, tenant_today(await self._tenant()))
        return await self._receivables.get(invoice.id)

    # ================================================================ credit and debit notes

    async def list_notes(
        self, invoice_id: uuid.UUID, *, cursor: str | None, limit: int | None
    ) -> Page[InvoiceNoteRead]:
        if await self._r.invoices.get_one(invoice_id) is None:
            raise NotFoundError(copy.PAYMENTS["invoice_not_found"])
        rows, next_cursor = await self._r.notes.for_invoice(invoice_id, cursor=cursor, limit=limit)
        return Page(items=[note_read(n) for n in rows], next_cursor=next_cursor)

    def _check_note_amounts(self, invoice: Invoice, *amounts: Decimal | None) -> None:
        for amount in amounts:
            if amount is not None and not fits_minor_unit(amount, invoice.currency):
                raise _unprocessable("amount_precision", currency=invoice.currency)

    def _check_balance(self, invoice: Invoice, after: Balance) -> None:
        if after.valid:
            return
        if after.credited > balance_of(invoice).credited:
            raise _conflict(
                "credit_exceeds_outstanding",
                outstanding=fmt(invoice.outstanding_amount, invoice.currency),
            )
        raise _conflict(
            "note_reduces_below_settled", settled=fmt(invoice.settled_amount, invoice.currency)
        )

    async def _apply(
        self, invoice: Invoice, kind: InvoiceNoteKind, delta: Decimal, *, on: date
    ) -> None:
        """Move the invoice's credited or debited amount by `delta` and follow up."""
        if kind is InvoiceNoteKind.CREDIT:
            invoice.credited_amount += delta
        else:
            invoice.debited_amount += delta
        before = rebalance(invoice)
        await settlement_changed(
            self._ctx, self._l, invoice, before, settled_on=on, tenant=await self._tenant()
        )
        self._touch(invoice)
        await self._r.invoices.flush()

    async def create_note(self, invoice_id: uuid.UUID, data: InvoiceNoteCreate) -> InvoiceNoteRead:
        invoice = await self._locked(invoice_id, None)
        if invoice.status == InvoiceStatus.DRAFT.value:
            raise _conflict("invoice_is_draft")
        if invoice.status == InvoiceStatus.CANCELLED.value:
            raise _conflict("invoice_cancelled")
        self._check_note_amounts(invoice, data.amount, data.tax_amount)
        balance = balance_of(invoice)
        after = (
            balance.with_note(credit=data.amount)
            if data.kind is InvoiceNoteKind.CREDIT
            else balance.with_note(debit=data.amount)
        )
        self._check_balance(invoice, after)
        tenant = await self._tenant()
        today = tenant_today(tenant)
        note = await self._r.notes.add(
            InvoiceNote(
                tenant_id=self._ctx.tenant_id,
                invoice_id=invoice.id,
                kind=data.kind.value,
                ref=await self._numbering.next(_NOTE_SERIES[data.kind]),
                status=InvoiceNoteStatus.ISSUED.value,
                note_date=data.note_date or today,
                currency=invoice.currency,
                amount=data.amount,
                tax_amount=data.tax_amount,
                reason=data.reason,
                created_by=self._ctx.actor_id,
                updated_by=self._ctx.actor_id,
            )
        )
        status_before = invoice.status
        await self._apply(invoice, data.kind, data.amount, on=note.note_date)
        kind_label = copy.INVOICE_NOTE_KIND_LABELS[data.kind.value]
        amount = fmt(data.amount, invoice.currency)
        await self._l.audit.record(
            self._ctx,
            action=AuditAction.CREATE,
            subject_type=NOTE,
            subject_id=note.id,
            summary=f"{kind_label} {note.ref} for {amount} on {invoice.ref}: {data.reason}"[:300],
        )
        await self._l.audit.record(
            self._ctx,
            action=AuditAction.UPDATE,
            subject_type=INVOICE,
            subject_id=invoice.id,
            summary=f"{kind_label} {note.ref} for {amount}",
            changes=self._balance_changes(invoice, status_before, data.kind, -data.amount),
        )
        await self._l.events.append(
            self._ctx,
            type="invoice_note.issued",
            subject_type=NOTE,
            subject_id=note.id,
            payload={
                "ref": note.ref,
                "invoice": invoice.ref,
                "kind": data.kind.value,
                "label": copy.PAYMENT_EVENTS["invoice_note.issued"],
            },
        )
        await self._signals.refresh(invoice.shipment_id, today)
        await self._r.notes.refresh(note)
        return note_read(note)

    def _balance_changes(
        self, invoice: Invoice, status_before: str, kind: InvoiceNoteKind, undo: Decimal
    ) -> dict[str, Any]:
        """Audit changes of one note's effect; `undo` is what reverses it."""
        field = "credited_amount" if kind is InvoiceNoteKind.CREDIT else "debited_amount"
        now = getattr(invoice, field)
        out: dict[str, Any] = {field: {"from": f"{now + undo:f}", "to": f"{now:f}"}}
        if status_before != invoice.status:
            out["status"] = {"from": status_before, "to": invoice.status}
        return out

    async def update_note(
        self,
        invoice_id: uuid.UUID,
        note_id: uuid.UUID,
        data: InvoiceNoteUpdate,
        *,
        expected_version: int,
    ) -> InvoiceNoteRead:
        """Change an issued note (the invoice moves by exactly the difference) or cancel it (the
        whole note is reversed). Lock order: invoice, then note."""
        invoice = await self._locked(invoice_id, None)
        note = await self._r.notes.get_one(invoice.id, note_id, lock=True)
        if note is None:
            raise NotFoundError(copy.PAYMENTS["note_not_found"])
        ensure_version(expected_version, note.version)
        if note.status == InvoiceNoteStatus.CANCELLED.value:
            raise _conflict("note_cancelled")
        kind = InvoiceNoteKind(note.kind)
        sent = data.model_fields_set
        cancelling = data.status is InvoiceNoteStatus.CANCELLED
        amount = data.amount if "amount" in sent and data.amount is not None else note.amount
        tax = data.tax_amount if "tax_amount" in sent else note.tax_amount
        self._check_note_amounts(invoice, amount, tax)
        if not cancelling and tax is not None and tax > amount:
            raise _unprocessable("note_tax_exceeds_amount")
        delta = -note.amount if cancelling else amount - note.amount
        balance = balance_of(invoice)
        after = (
            balance.with_note(credit=delta)
            if kind is InvoiceNoteKind.CREDIT
            else balance.with_note(debit=delta)
        )
        self._check_balance(invoice, after)
        changes: dict[str, Any] = {}

        def put(field: str, value: object) -> None:
            before = getattr(note, field)
            if before != value:
                changes[field] = {"from": jsonable(before), "to": jsonable(value)}
                setattr(note, field, value)

        if cancelling:
            put("status", InvoiceNoteStatus.CANCELLED.value)
            put("cancel_reason", data.cancel_reason)
            note.cancelled_at = clock.now()
        else:
            put("amount", amount)
            put("tax_amount", tax)
            if "reason" in sent and data.reason is not None:
                put("reason", data.reason)
            if "note_date" in sent and data.note_date is not None:
                put("note_date", data.note_date)
        if not changes:
            return note_read(note)
        note.version += 1
        note.updated_by = self._ctx.actor_id
        status_before = invoice.status
        if delta:
            await self._apply(invoice, kind, delta, on=note.note_date)
        await self._r.notes.flush()
        event = "invoice_note.cancelled" if cancelling else "invoice_note.updated"
        await self._l.audit.record(
            self._ctx,
            action=AuditAction.UPDATE,
            subject_type=NOTE,
            subject_id=note.id,
            summary=f"{copy.INVOICE_NOTE_KIND_LABELS[note.kind]} {note.ref} "
            + ("cancelled" if cancelling else "changed"),
            changes=changes,
        )
        if delta:
            await self._l.audit.record(
                self._ctx,
                action=AuditAction.UPDATE,
                subject_type=INVOICE,
                subject_id=invoice.id,
                summary=f"{copy.INVOICE_NOTE_KIND_LABELS[note.kind]} {note.ref} "
                + ("cancelled" if cancelling else "changed"),
                changes=self._balance_changes(invoice, status_before, kind, -delta),
            )
            await self._signals.refresh(invoice.shipment_id, tenant_today(await self._tenant()))
        await self._l.events.append(
            self._ctx,
            type=event,
            subject_type=NOTE,
            subject_id=note.id,
            payload={"ref": note.ref, "invoice": invoice.ref, "label": copy.PAYMENT_EVENTS[event]},
        )
        await self._r.notes.refresh(note)
        return note_read(note)
