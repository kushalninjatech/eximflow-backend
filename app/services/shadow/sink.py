"""Where a job's output goes in shadow mode (ADR 0210 §6, ADR 0212).

- `ShadowSink` is the one thing a job writes to in shadow: `ApprovalService.propose`,
  `DocumentFieldService.write_extracted`, intake linking and the other jobs take one instead of
  writing records, approvals or outbox items.
- `DbShadowSink` writes `shadow_runs` in the caller's transaction (deduplicated per job output).
- `CollectingShadowSink` keeps runs in memory for work done inside a `dry_run` (a SAVEPOINT that is
  rolled back): the job runs its real code, everything it wrote is undone, and only the collected
  runs are written afterwards.
- `app.db.dry_run.dry_run(session)` is that SAVEPOINT.
"""

from __future__ import annotations

from typing import Protocol

from app.core import clock
from app.core.ids import new_id
from app.core.logging import get_logger
from app.core.shadow import OBSERVE_WINDOW, ShadowRunStatus
from app.core.tenancy import TenantContext
from app.models.shadow import ShadowRun
from app.repositories.shadow import ShadowRunRepository
from app.schemas.shadow import ShadowRunCreate, ShadowRunRef

log = get_logger("shadow")


class ShadowSink(Protocol):
    async def record(self, run: ShadowRunCreate) -> ShadowRunRef: ...


class DbShadowSink:
    """Writes shadow runs in the caller's tenant transaction."""

    def __init__(self, ctx: TenantContext, runs: ShadowRunRepository) -> None:
        self._ctx = ctx
        self._runs = runs

    async def record(self, run: ShadowRunCreate) -> ShadowRunRef:
        now = clock.now()
        row, created = await self._runs.add_unique(
            ShadowRun(
                id=new_id(),
                created_at=now,
                tenant_id=self._ctx.tenant_id,
                job=run.job.value,
                subject_type=run.subject_type,
                subject_id=run.subject_id,
                action_type=run.action_type,
                recipient_class=run.recipient_class,
                output=dict(run.output),
                context=dict(run.context),
                ai_run_ids=list(run.ai_run_ids),
                model=run.model,
                prompt_version=run.prompt_version,
                confidence=run.confidence,
                dedupe_key=run.dedupe_key,
                observe_until=run.observe_until or now + OBSERVE_WINDOW[run.job],
                status=ShadowRunStatus.PENDING.value,
            )
        )
        if created:
            log.info("shadow_run_recorded", job=run.job.value, subject_type=run.subject_type)
        return ShadowRunRef(id=row.id, created_at=row.created_at, created=created)


class CollectingShadowSink:
    """Keeps runs in memory (inside a `dry_run`); `flush` writes them to a real sink."""

    def __init__(self) -> None:
        self.runs: list[ShadowRunCreate] = []

    async def record(self, run: ShadowRunCreate) -> ShadowRunRef:
        self.runs.append(run)
        return ShadowRunRef(id=new_id(), created_at=clock.now(), created=True)

    def update(self, index: int, run: ShadowRunCreate) -> None:
        self.runs[index] = run

    async def flush(self, sink: ShadowSink) -> list[ShadowRunRef]:
        refs = [await sink.record(run) for run in self.runs]
        self.runs = []
        return refs
