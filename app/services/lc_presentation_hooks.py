"""Paid and reverted by the payment's own events (#350, ADR 0397 §9).

An in-transaction event hook (ADR 0076) on `outgoing_payment.recorded` and
`outgoing_payment.cancelled`: the presentation linked to the payment moves to `paid`, or back to
`accepted` with the link cleared so a new payable can be set. Payment logic stays in
`OutgoingPaymentService`; a failing hook never fails the payment (it runs in a savepoint).
"""

from __future__ import annotations

from typing import Final

from app.core.tenancy import TenantContext
from app.models.audit import DomainEvent
from app.repositories import event_hooks
from app.repositories.activity import AuditRepository, EventRepository
from app.repositories.event_hooks import HookScope
from app.repositories.lc_presentation_received import LCPresentationReceivedRepository
from app.repositories.reliability import TimerRepository
from app.services.lc_presentation_received_service import LCPresentationReceivedService

HOOK_NAME: Final = "lc_presentations.payment"
RECORDED: Final = "outgoing_payment.recorded"
CANCELLED: Final = "outgoing_payment.cancelled"
EVENT_TYPES: Final = frozenset({RECORDED, CANCELLED})


async def on_payment(scope: HookScope, ctx: TenantContext, event: DomainEvent) -> None:
    if event.subject_id is None:
        return
    service = LCPresentationReceivedService(
        ctx,
        scope.repo(LCPresentationReceivedRepository),
        scope.repo(TimerRepository),
        scope.repo(AuditRepository),
        scope.repo(EventRepository),
    )
    ref = event.payload.get("ref")
    ref_text = str(ref) if ref is not None else None
    if event.type == RECORDED:
        await service.payment_recorded(event.subject_id, ref_text)
    elif event.type == CANCELLED:
        await service.payment_cancelled(event.subject_id, ref_text)


def install() -> None:
    """Called at app and worker start-up (idempotent)."""
    event_hooks.register(HOOK_NAME, EVENT_TYPES, on_payment)
