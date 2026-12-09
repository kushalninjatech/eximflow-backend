"""Changes to the data behind issued documents schedule a staleness check (ADR 0711, ADR 0076).

An in-transaction event hook sees the source events below and, only when the workspace has an
issued generated document, schedules a `compose.staleness_check` timer for the event's record,
due at the end of the current minute plus 30 seconds. The key carries the minute, so any number of
changes to one record within a minute share one timer, and a fired timer's key is never reused.
The hook does one `EXISTS` and one `schedule`: the check itself (loading master data again,
comparing) runs in the worker's timer handler, never in the writer's transaction. A failing hook
never fails the business write; a failing check is retried by the dispatcher (ADR 0042).

`booking.updated`, `company.address` and `company.legal_name` are left out: nothing emits them
(the first is only a record-change kind, the others are onboarding check keys). Our own company's
changes arrive as `workspace.updated` (the profile, subject tenant), `legal_entity.updated` and
`company_bank_account.{created,updated,archived}`, which the bank service builds as an f-string.
"""

from __future__ import annotations

from datetime import timedelta
from typing import TYPE_CHECKING, Final, cast

from app.core import clock
from app.core.compose_constants import COMPOSE_STALENESS_TIMER
from app.core.logging import get_logger
from app.core.tenancy import TenantContext
from app.models.audit import DomainEvent
from app.repositories import event_hooks
from app.repositories.compose import ComposeRepositories, GeneratedStalenessRepository
from app.repositories.event_hooks import HookScope
from app.repositories.reliability import TimerRepository
from app.services.compose_staleness_service import SUBJECTS, ComposeStalenessService

if TYPE_CHECKING:
    from app.clients.pdf.base import PdfRenderer
    from app.clients.storage.base import ObjectStorage
    from app.repositories.unit_of_work import UnitOfWork
    from app.services.approval_service import ApprovalService
    from app.services.check_service import CheckService
    from app.services.compose_service import ComposeService
    from app.services.document_service import DocumentService
    from app.services.numbering_service import NumberingService
    from app.services.timer_handlers import TimerHandlerRegistry, TimerJob

log = get_logger("compose.staleness.hooks")

HOOK_NAME = "compose.staleness"
EVENT_TYPES: Final = frozenset(
    {
        "shipment.updated",
        "shipment.line_added",
        "shipment.line_updated",
        "shipment.line_removed",
        "shipment.packing_list_saved",
        "shipment.packing_list_finalized",
        "shipment.container_updated",
        "shipment.container_content_added",
        "shipment.container_content_updated",
        "shipment.container_content_removed",
        "shipment.si_updated",
        "shipment.dg_declaration_updated",
        "shipment.vgm_declared",
        "shipment.schedule_changed",
        "shipment.booking_updated",
        "shipment.transport_document_updated",
        "origin_certificate.updated",
        "sales_order.updated",
        "sales_order.amended",
        "sales_order.line_cancelled",
        "invoice.updated",
        "invoice.issued",
        "invoice.tax_treatment_changed",
        "party.updated",
        "party.merged",
        "legal_entity.updated",
        "company_bank_account.created",
        "company_bank_account.updated",
        "company_bank_account.archived",
        "workspace.updated",
    }
)
DEBOUNCE_AFTER_MINUTE = timedelta(minutes=1, seconds=30)


async def _hook(scope: HookScope, ctx: TenantContext, event: DomainEvent) -> None:
    if event.subject_id is None or event.subject_type not in SUBJECTS:
        return
    if not await scope.repo(GeneratedStalenessRepository).any_issued():
        return
    minute = clock.now().replace(second=0, microsecond=0)
    await scope.repo(TimerRepository).schedule(
        tenant_id=ctx.tenant_id,
        kind=COMPOSE_STALENESS_TIMER,
        subject_type=event.subject_type,
        subject_id=event.subject_id,
        due_at=minute + DEBOUNCE_AFTER_MINUTE,
        payload={"event": event.type},
        dedupe_key=(
            f"{COMPOSE_STALENESS_TIMER}:{event.subject_type}:{event.subject_id}:{minute:%Y%m%d%H%M}"
        ),
    )


def install() -> None:
    """Called at app and worker start-up (idempotent)."""
    event_hooks.register(HOOK_NAME, EVENT_TYPES, _hook)


def staleness_service(ctx: TenantContext, uow: UnitOfWork) -> ComposeStalenessService:
    """The check service on the timer's transaction. It only needs the compose loader, which
    reads master data through the repositories; the collaborators that render, number and store
    are never touched by a check, so none is built."""
    from app.services.compose_service import ComposeService, ComposeSettings

    repos = ComposeRepositories.on(uow.timers.db)

    def factory() -> ComposeService:
        return ComposeService(
            ctx,
            repos,
            documents=cast("DocumentService", None),
            checks=cast("CheckService", None),
            approvals=cast("ApprovalService", None),
            numbering=cast("NumberingService", None),
            pdf=cast("PdfRenderer", None),
            storage=cast("ObjectStorage", None),
            settings=ComposeSettings(),
        )

    return ComposeStalenessService(ctx, repos, factory)


async def handle_staleness_check(ctx: TenantContext, uow: UnitOfWork, job: TimerJob) -> None:
    """Timer handler: recompute the flags of the documents the record can affect (idempotent)."""
    changed = await staleness_service(ctx, uow).check_subject(job.subject_type, job.subject_id)
    log.info(
        "staleness_checked",
        subject_type=job.subject_type,
        subject_id=str(job.subject_id),
        flipped=changed,
    )


def register_compose_staleness_timers(registry: TimerHandlerRegistry) -> None:
    registry.register(COMPOSE_STALENESS_TIMER, handle_staleness_check)
