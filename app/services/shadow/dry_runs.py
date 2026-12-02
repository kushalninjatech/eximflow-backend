"""Jobs that run their real code in shadow mode inside a dry run (ADR 0212).

Follow-ups and Live tracking's buyer updates write many records on the way to a proposal
(follow-up rows and steps, timers, tasks, milestones, alerts). In shadow they run unchanged inside
a SAVEPOINT that is always rolled back, with an `ApprovalService` whose `propose` records into a
`CollectingShadowSink`. Everything the job wrote disappears; only the collected shadow runs are
written, after the rollback. The faithful code path is what is measured, and nothing it produces
can reach a record, an approval or the outbox.
"""

from __future__ import annotations

import uuid
from collections.abc import Awaitable, Callable
from datetime import datetime

from pydantic import JsonValue

from app.core.compose_constants import FollowUpKind
from app.core.logging import get_logger
from app.core.shadow import ShadowJob, shadow_scope
from app.core.shipment_constants import CUTOFF_DONE_MILESTONE, CutoffKind
from app.core.tenancy import TenantContext
from app.db.dry_run import dry_run
from app.db.session import DbSession
from app.repositories.approval import ApprovalRepositories
from app.repositories.follow_up import FollowUpRepositories
from app.repositories.shadow import ShadowRunRepository
from app.schemas.shadow import ShadowRunRef
from app.services.approval_service import ApprovalService, ApprovalSettings
from app.services.shadow.sink import CollectingShadowSink, DbShadowSink

log = get_logger("shadow.dry_runs")


def shadow_approvals(
    ctx: TenantContext, db: DbSession, job: ShadowJob
) -> tuple[ApprovalService, CollectingShadowSink]:
    sink = CollectingShadowSink()
    service = ApprovalService(
        ctx,
        ApprovalRepositories.on(db),
        settings=ApprovalSettings.from_config(),
        shadow=sink,
        shadow_job=job,
    )
    return service, sink


async def run_dry[T](
    ctx: TenantContext,
    db: DbSession,
    job: ShadowJob,
    work: Callable[[ApprovalService], Awaitable[T]],
    *,
    enrich: Callable[[CollectingShadowSink], Awaitable[None]] | None = None,
) -> list[ShadowRunRef]:
    """Run `work` with a shadow `ApprovalService`, roll everything back, then write the shadow
    runs it collected. `enrich` sees the rolled-back records before they go (to add context)."""
    approvals, sink = shadow_approvals(ctx, db, job)
    with shadow_scope(job):
        async with dry_run(db):
            await work(approvals)
            if enrich is not None and sink.runs:
                await enrich(sink)
    refs = await sink.flush(DbShadowSink(ctx, ShadowRunRepository(db)))
    log.info("shadow_dry_run", job=job.value, runs=len(refs))
    return refs


def follow_up_enricher(
    repos: FollowUpRepositories,
) -> Callable[[CollectingShadowSink], Awaitable[None]]:
    """A follow-up proposal names a follow-up row that is about to be rolled back: copy what the
    comparator needs (party, item, how it arrives) and key the run on the follow-up's own stable
    key, so the same item is measured once (its first reminder), however often it is rescanned."""

    async def enrich(sink: CollectingShadowSink) -> None:
        for i, run in enumerate(sink.runs):
            fu = await repos.follow_ups.get(run.subject_id)
            if fu is None:  # pragma: no cover - the proposal names the row it came from
                continue
            arrival = _arrival(fu.kind, fu.dedupe_key, fu.subject_id)
            context: dict[str, JsonValue] = {
                **run.context,
                "follow_up_key": fu.dedupe_key,
                "kind": fu.kind,
                "item": fu.item,
                "party_id": _s(fu.party_id),
                "shipment_id": _s(fu.shipment_id),
                "due_at": _t(fu.due_at),
                **arrival,
            }
            subject_type, subject_id = (
                ("shipment", fu.shipment_id) if fu.shipment_id else ("party", fu.party_id)
            )
            sink.update(
                i,
                run.model_copy(
                    update={
                        "subject_type": subject_type,
                        "subject_id": subject_id or run.subject_id,
                        "context": context,
                        "dedupe_key": f"{ShadowJob.FOLLOW_UPS.value}:{fu.dedupe_key}"[:200],
                    }
                ),
            )

    return enrich


def _arrival(kind: str, dedupe_key: str, subject_id: uuid.UUID | None) -> dict[str, JsonValue]:
    """How the comparator sees the awaited item arrive (deterministic, from the follow-up)."""
    parts = dedupe_key.split(":")
    if kind == FollowUpKind.MISSING_DOCUMENT and len(parts) > 3:
        return {"arrival": "document", "document_type": parts[3]}
    if kind == FollowUpKind.CUTOFF and len(parts) > 3:
        try:
            return {
                "arrival": "milestone",
                "milestone": CUTOFF_DONE_MILESTONE[CutoffKind(parts[3])],
            }
        except ValueError:
            return {"arrival": "none"}
    if kind == FollowUpKind.COMMITMENT and subject_id is not None:
        return {"arrival": "commitment", "commitment_id": str(subject_id)}
    return {"arrival": "none"}


def _s(value: uuid.UUID | None) -> str | None:
    return str(value) if value is not None else None


def _t(value: datetime | None) -> str | None:
    return value.isoformat() if value is not None else None


def buyer_update_enricher() -> Callable[[CollectingShadowSink], Awaitable[None]]:
    """Buyer updates: one shadow run per alert (the proposal's own dedupe key is per alert)."""

    async def enrich(sink: CollectingShadowSink) -> None:
        for i, run in enumerate(sink.runs):
            context = {**run.context, "shipment_id": str(run.subject_id)}
            sink.update(i, run.model_copy(update={"context": context}))

    return enrich
