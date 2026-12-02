"""The `screening.rescreen` timer (ADR 0235 §5): after a list update, re-screen this workspace's
live parties not yet screened against the current versions, a batch per run. When a batch is
full, the next run is scheduled at once (its own dedupe key); parties screened by then are no
longer stale, so a repeat delivery or an overlap with another list's timer screens nobody twice.
"""

from __future__ import annotations

from typing import TYPE_CHECKING

from app.core import clock
from app.core.config import get_settings
from app.core.logging import get_logger
from app.core.screening_constants import RESCREEN_TIMER
from app.core.tenancy import TenantContext
from app.services.screening.service import PartyScreeningRepositories, PartyScreeningService

if TYPE_CHECKING:
    from app.repositories.unit_of_work import UnitOfWork
    from app.services.timer_handlers import TimerHandlerRegistry, TimerJob

log = get_logger("screening")


async def handle_rescreen(ctx: TenantContext, uow: UnitOfWork, job: TimerJob) -> None:
    batch = get_settings().screening_rescreen_batch
    service = PartyScreeningService(ctx, uow.repo(PartyScreeningRepositories.on))
    screened = await service.rescreen_stale(limit=batch)
    log.info("screening_rescreen", screened=screened, timer_id=str(job.id))
    if screened < batch:
        return
    page = int(job.payload.get("page", 0)) + 1
    base = job.dedupe_key or f"{RESCREEN_TIMER}:{job.subject_id}"
    await uow.timers.schedule(
        tenant_id=ctx.tenant_id,
        kind=RESCREEN_TIMER,
        subject_type=job.subject_type,
        subject_id=job.subject_id,
        due_at=clock.now(),
        payload={**job.payload, "page": page},
        dedupe_key=f"{base.split('#')[0]}#{page}",
    )


def register_screening_timers(registry: TimerHandlerRegistry) -> None:
    registry.register(RESCREEN_TIMER, handle_rescreen)
