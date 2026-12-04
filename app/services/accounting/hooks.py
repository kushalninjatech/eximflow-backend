"""Domain events become accounting sync work through a timer, as Tally's do (ADR 0116, ADR 0395 §7).

An in-transaction event hook (ADR 0076) sees exactly the events Tally reconciles on
(`app.services.tally.hooks.EVENT_SOURCES`) and, only while the workspace has accounting books
connected, schedules an `accounting.reconcile` timer due now for the event's record (deduped per
event). The worker's timer dispatcher runs `handle_reconcile`, which brings the record's sync items
in line with it. A rolled-back change schedules nothing; a failing hook never fails the business
write; a failing reconcile is retried with backoff and parked for a person after the dispatcher's
last attempt (ADR 0042), so a transient error never loses an item; running a reconcile twice
changes nothing.
"""

from __future__ import annotations

from typing import TYPE_CHECKING, Final

from app.core import clock
from app.core.accounting_constants import AccountingTimer
from app.core.logging import get_logger
from app.core.tenancy import TenantContext
from app.models.audit import DomainEvent
from app.repositories import event_hooks
from app.repositories.accounting import AccountingConnectionRepository, AccountingRepositories
from app.repositories.event_hooks import HookScope
from app.repositories.reliability import TimerRepository
from app.services.accounting.engine import AccountingSyncEngine
from app.services.tally.hooks import EVENT_SOURCES as TALLY_EVENT_SOURCES

if TYPE_CHECKING:
    from app.repositories.unit_of_work import UnitOfWork
    from app.services.timer_handlers import TimerHandlerRegistry, TimerJob

log = get_logger("accounting.hooks")

HOOK_NAME = "accounting.sync"
# Event type -> the record reconciled (its subject): the same events as Tally.
EVENT_SOURCES: Final[dict[str, str]] = dict(TALLY_EVENT_SOURCES)


async def _hook(scope: HookScope, ctx: TenantContext, event: DomainEvent) -> None:
    if event.subject_id is None:
        return
    if await scope.repo(AccountingConnectionRepository).active() is None:
        return
    await scope.repo(TimerRepository).schedule(
        tenant_id=ctx.tenant_id,
        kind=AccountingTimer.RECONCILE.value,
        subject_type=EVENT_SOURCES[event.type],
        subject_id=event.subject_id,
        due_at=clock.now(),
        payload={"event": event.type},
        dedupe_key=f"{AccountingTimer.RECONCILE.value}:{event.id}",
    )


def install() -> None:
    """Called at app and worker start-up (idempotent)."""
    event_hooks.register(HOOK_NAME, frozenset(EVENT_SOURCES), _hook)


async def handle_reconcile(ctx: TenantContext, uow: UnitOfWork, job: TimerJob) -> None:
    """Timer handler: make the record's sync items match it (idempotent)."""
    engine = AccountingSyncEngine(ctx, uow.repo(AccountingRepositories.on))
    await engine.reconcile(job.subject_type, job.subject_id)
    log.info("accounting_reconciled", subject_type=job.subject_type, subject_id=str(job.subject_id))


def register_accounting_timers(registry: TimerHandlerRegistry) -> None:
    registry.register(AccountingTimer.RECONCILE.value, handle_reconcile)
