"""Commissions are earned, taken back and settled by the invoice and payment events (ADR 0411).

In-transaction event hooks (ADR 0076): an issued invoice, a receipt matched to invoices (or a held
advance applied), a match undone, a credit note, a cancelled invoice, and a payment out recorded or
cancelled. The work stays in `CommissionAccrualService`; a failing hook never fails the invoice or
the payment (it runs in a savepoint), and every accrual is idempotent per source event, so an
event delivered twice accrues once.
"""

from __future__ import annotations

import uuid
from typing import Final

from app.core.tenancy import TenantContext
from app.models.audit import DomainEvent
from app.repositories import event_hooks
from app.repositories.activity import AuditRepository, EventRepository
from app.repositories.commission_accrual import CommissionAccrualRepository
from app.repositories.event_hooks import HookScope
from app.services.commission_accrual_service import CommissionAccrualService

HOOK_NAME: Final = "commissions.accruals"
INVOICE_ISSUED: Final = "invoice.issued"
INVOICE_CANCELLED: Final = "invoice.cancelled"
MATCHED: Final = frozenset({"payment.allocated", "payment.auto_allocated", "advance.applied"})
UNDONE: Final = frozenset({"payment.allocation_reversed", "advance.application_reversed"})
NOTES: Final = frozenset({"invoice_note.issued", "invoice_note.updated", "invoice_note.cancelled"})
PAYMENT_RECORDED: Final = "outgoing_payment.recorded"
PAYMENT_CANCELLED: Final = "outgoing_payment.cancelled"
PAYMENT_UPDATED: Final = "outgoing_payment.updated"
EVENT_TYPES: Final = frozenset(
    {
        INVOICE_ISSUED,
        INVOICE_CANCELLED,
        PAYMENT_UPDATED,
        *NOTES,
        PAYMENT_RECORDED,
        PAYMENT_CANCELLED,
        *MATCHED,
        *UNDONE,
    }
)


def _service(scope: HookScope, ctx: TenantContext) -> CommissionAccrualService:
    return CommissionAccrualService(
        ctx,
        scope.repo(CommissionAccrualRepository),
        scope.repo(AuditRepository),
        scope.repo(EventRepository),
    )


async def on_event(scope: HookScope, ctx: TenantContext, event: DomainEvent) -> None:
    if event.subject_id is None:
        return
    service = _service(scope, ctx)
    kind = event.type
    if kind == INVOICE_ISSUED:
        await service.on_invoice_issued(event.subject_id)
    elif kind == INVOICE_CANCELLED:
        await service.on_invoice_cancelled(event.subject_id)
    elif kind in NOTES:
        await service.on_credit_note(event.subject_id)
    elif kind in MATCHED:
        await service.on_receipt_matched(event.subject_id)
    elif kind in UNDONE:
        raw = event.payload.get("allocation_id")
        if raw is not None:
            await service.on_match_undone(uuid.UUID(str(raw)))
    elif kind == PAYMENT_RECORDED:
        await service.on_payment_recorded(event.subject_id)
    elif kind == PAYMENT_UPDATED:
        await service.on_payment_updated(event.subject_id)
    elif kind == PAYMENT_CANCELLED:
        await service.on_payment_cancelled(event.subject_id)


def install() -> None:
    """Called at app and worker start-up (idempotent)."""
    event_hooks.register(HOOK_NAME, EVENT_TYPES, on_event)
