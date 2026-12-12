"""Domain events become Tally sync work through a timer (ADR 0116), never from a request handler.

An in-transaction event hook (ADR 0076) sees the money and party events and, only while the
workspace has Tally sync on, schedules a `tally.reconcile` timer due now for the record (deduped
per event). The worker's timer dispatcher runs `handle_reconcile`, which brings the record's sync
items in line with it. A rolled-back change schedules nothing; a failing hook never fails the
business write; running a reconcile twice changes nothing.
"""

from __future__ import annotations

import uuid
from typing import TYPE_CHECKING, Final

from app.core import clock
from app.core.exceptions import ConflictError, NotFoundError, UnprocessableError
from app.core.logging import get_logger
from app.core.tally_constants import SyncSource, TallyTimer
from app.core.tenancy import TenantContext
from app.models.audit import DomainEvent
from app.repositories import event_hooks
from app.repositories.activity import AuditRepository, EventRepository
from app.repositories.event_hooks import HookScope
from app.repositories.reliability import TimerRepository
from app.repositories.tally import TallyRepositories, TallySettingsRepository
from app.schemas.tally import JobResult
from app.services.tally.bridge import BridgeIdentity, BridgeSettings, TallyBridgeService
from app.services.tally.engine import PAYMENT_SUBJECT, TallySyncEngine

if TYPE_CHECKING:
    from app.repositories.unit_of_work import UnitOfWork
    from app.services.timer_handlers import TimerHandlerRegistry, TimerJob

log = get_logger("tally.hooks")

HOOK_NAME = "tally.sync"
# Event type -> the record reconciled (its subject).
EVENT_SOURCES: Final[dict[str, str]] = {
    "party.created": "party",
    "party.updated": "party",
    "invoice.issued": "invoice",
    "invoice.cancelled": "invoice",
    "invoice_note.issued": "invoice_note",
    "invoice_note.updated": "invoice_note",
    "invoice_note.cancelled": "invoice_note",
    "payment.allocated": PAYMENT_SUBJECT,
    "payment.auto_allocated": PAYMENT_SUBJECT,
    "payment.allocation_reversed": PAYMENT_SUBJECT,
}
# --- #654 purchase vouchers: kept apart because `app/services/accounting/hooks.py` copies
# EVENT_SOURCES for Zoho/Xero/QuickBooks, which don't post bills yet (ADR 0732).
PURCHASE_EVENT_SOURCES: Final[dict[str, str]] = {
    "vendor_bill.approved": SyncSource.VENDOR_BILL.value,
    "vendor_bill.draft": SyncSource.VENDOR_BILL.value,
    "vendor_bill.cancelled": SyncSource.VENDOR_BILL.value,
    "outgoing_payment.recorded": SyncSource.OUTGOING_PAYMENT.value,
    "outgoing_payment.cancelled": SyncSource.OUTGOING_PAYMENT.value,
}
# --- end #654


async def _hook(scope: HookScope, ctx: TenantContext, event: DomainEvent) -> None:
    if event.subject_id is None:
        return
    settings = await scope.repo(TallySettingsRepository).current()
    if settings is None or not settings.enabled:
        return
    source = (EVENT_SOURCES | PURCHASE_EVENT_SOURCES)[event.type]
    await scope.repo(TimerRepository).schedule(
        tenant_id=ctx.tenant_id,
        kind=TallyTimer.RECONCILE.value,
        subject_type=source,
        subject_id=event.subject_id,
        due_at=clock.now(),
        payload={"event": event.type},
        dedupe_key=f"{TallyTimer.RECONCILE.value}:{event.id}",
    )


def install() -> None:
    """Called at app and worker start-up (idempotent)."""
    event_hooks.register(HOOK_NAME, frozenset(EVENT_SOURCES | PURCHASE_EVENT_SOURCES), _hook)


async def handle_reconcile(ctx: TenantContext, uow: UnitOfWork, job: TimerJob) -> None:
    """Timer handler: make the record's sync items match it (idempotent)."""
    engine = TallySyncEngine(ctx, uow.repo(TallyRepositories.on))
    await engine.reconcile(job.subject_type, job.subject_id)
    log.info("tally_reconciled", subject_type=job.subject_type, subject_id=str(job.subject_id))


def register_tally_timers(registry: TimerHandlerRegistry) -> None:
    registry.register(TallyTimer.RECONCILE.value, handle_reconcile)
    # --- #747 tally bridge holds
    registry.register(TallyTimer.PARKED_RESULT.value, handle_parked_result)


# --- #747 tally bridge holds
async def handle_parked_result(ctx: TenantContext, uow: UnitOfWork, job: TimerJob) -> None:
    """Timer handler: apply a job result the bridge posted while the workspace was held
    (ADR 0761). Runs in the dispatcher's transaction, so it only touches the database."""
    p = job.payload
    identity = BridgeIdentity(
        tenant_id=ctx.tenant_id,
        key_row_id=uuid.UUID(p["key_row_id"]),
        key_id=p["key_id"],
        bridge_id=uuid.UUID(p["bridge_id"]),
        hold=None,
    )
    db = uow.timers.db
    service = TallyBridgeService(
        ctx,
        identity,
        TallyRepositories.on(db),
        AuditRepository(db),
        EventRepository(db),
        settings=BridgeSettings(),
    )
    try:
        await service.report(job.subject_id, JobResult.model_validate(p["result"]))
    except (NotFoundError, ConflictError, UnprocessableError) as exc:
        log.warning(
            "tally_parked_result_dropped",
            job_id=str(job.subject_id),
            code=(exc.details or {}).get("code"),
        )


# --- end #747
