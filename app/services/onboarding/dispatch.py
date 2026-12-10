"""The onboarding dispatcher (ADR 0724): reads one file of a batch with the handler for its kind,
stores what was found as `raw` proposals, and consolidates the batch once nothing is left to read.

Runs in the workers as the tenant's SYSTEM actor. A handler never raises into the task: any
exception leaves the file `failed` / `read_failed` (logged by type only, never with content). No
transaction is open while a handler runs; the result is written in one tenant transaction that
holds the batch's row lock, so exactly one of the last files to finish queues consolidation.
"""

from __future__ import annotations

import uuid
from collections.abc import Callable, Mapping
from dataclasses import dataclass, field, replace
from datetime import timedelta
from decimal import Decimal
from typing import Final

from app.clients.queue.base import TaskQueue
from app.clients.storage.base import ObjectStorage
from app.core import clock, copy
from app.core.constants import AuditAction, TaskQueueName
from app.core.logging import get_logger
from app.core.onboarding_constants import (
    CONSOLIDATE_TASK,
    SUBJECT_IMPORT,
    FileReason,
    FileStatus,
    ProposalStatus,
    SourceKind,
)
from app.core.tenancy import TenantContext
from app.db.after_commit import after_commit
from app.db.session import SessionMaker
from app.models.onboarding_import import OnboardingImportFile, OnboardingProposal
from app.repositories.identity import TenantRepository
from app.repositories.onboarding_import import OnboardingRepositories, onboarding_repositories
from app.services.onboarding.company_facts import propose_company_facts
from app.services.onboarding.consolidate import consolidate
from app.services.onboarding.handlers import (
    ConsolidationSummary,
    FileHandler,
    FileJob,
    HandlerDeps,
    HandlerResult,
    RawProposal,
)
from app.services.onboarding.readers.documents import build_document_handler
from app.services.onboarding.readers.spreadsheet import build_spreadsheet_handler
from app.services.onboarding.readers.tally import build_tally_handler
from app.services.onboarding_import_service import system_context

log = get_logger("onboarding.dispatch")

STALE_AFTER: Final = timedelta(minutes=30)
MAX_ATTEMPTS: Final = 3
_DONE: Final = frozenset({FileStatus.READ, FileStatus.NEEDS_MANUAL, FileStatus.FAILED})
_ACTIVE: Final = (FileStatus.QUEUED, FileStatus.READING)
_DOCUMENTS: Final = frozenset({SourceKind.PDF, SourceKind.IMAGE})

HandlerFactory = Callable[[HandlerDeps], FileHandler]

FACTORIES: Final[Mapping[SourceKind, HandlerFactory]] = {
    SourceKind.PDF: build_document_handler,
    SourceKind.IMAGE: build_document_handler,
    SourceKind.SPREADSHEET: build_spreadsheet_handler,
    SourceKind.TALLY_XML: build_tally_handler,
}


@dataclass(frozen=True, slots=True)
class _Claimed:
    job: FileJob
    # The attempt this worker claimed: a stale reclaim and redelivery start a newer one, and
    # only the newest attempt may write the result.
    attempts: int


@dataclass
class _Handlers:
    """The handler per kind: injected (tests), or built once from the deps on first use."""

    given: Mapping[SourceKind, FileHandler] | None
    deps: Callable[[], HandlerDeps] | None
    built: dict[HandlerFactory, FileHandler] = field(default_factory=dict)

    def for_kind(self, kind: SourceKind) -> FileHandler | None:
        if self.given is not None:
            return self.given.get(kind)
        factory = FACTORIES.get(kind)
        if factory is None or self.deps is None:
            return None
        if factory not in self.built:
            self.built[factory] = factory(self.deps())
        return self.built[factory]


class OnboardingDispatcher:
    def __init__(
        self,
        sessions: SessionMaker,
        storage: ObjectStorage,
        queue: TaskQueue,
        *,
        deps: Callable[[], HandlerDeps] | None = None,
        handlers: Mapping[SourceKind, FileHandler] | None = None,
        stale_after: timedelta = STALE_AFTER,
        max_attempts: int = MAX_ATTEMPTS,
    ) -> None:
        self._sessions = sessions
        self._storage = storage
        self._queue = queue
        self._handlers = _Handlers(handlers, deps)
        self._stale_after = stale_after
        self._max_attempts = max_attempts

    # ---------------------------------------------------------------- read one file

    async def read(self, ctx: TenantContext, file_id: uuid.UUID) -> FileStatus | None:
        """Read one file; None when it wasn't claimable (a redelivery, or another worker has
        it). Returns the status the file ended in."""
        system = system_context(ctx)
        claimed = await self._claim(system, file_id)
        if claimed is None:
            return None
        if isinstance(claimed, FileStatus):
            return claimed
        result = await self._run(claimed.job)
        return await self._store(system, claimed, result)

    async def _claim(self, ctx: TenantContext, file_id: uuid.UUID) -> _Claimed | FileStatus | None:
        async with onboarding_repositories(ctx, self._sessions) as repos:
            gave_up = await self._reclaim_stale(ctx, repos, file_id)
            if gave_up:
                return FileStatus.FAILED
            row = await repos.files.claim(file_id)
            if row is None:
                return None
            batch = await repos.imports.get(row.onboarding_import_id)
            if batch is None:  # pragma: no cover - the file's key holds it
                return None
            tenant = await TenantRepository(repos.files.db).get(ctx.tenant_id)
            names = (
                tuple(
                    n.strip()
                    for n in (tenant.name, tenant.legal_name, tenant.trade_name)
                    if n and n.strip()
                )
                if tenant
                else ()
            )
            job = FileJob(
                ctx=ctx,
                onboarding_import_id=batch.id,
                file_id=row.id,
                filename=row.filename,
                mime_type=row.mime_type,
                source_kind=SourceKind(row.source_kind),
                data=b"",
                home_country=batch.home_country,
                company_names=tuple(dict.fromkeys(names)),
                budget_left_usd=max(batch.budget_usd - batch.cost_usd, Decimal(0)),
                uploaded_by=row.created_by,
            )
            file_key = row.file_key
            attempts = row.attempts
        # Bytes are loaded outside the transaction; a missing object fails the file below.
        try:
            data = await self._storage.get(ctx, file_key) if file_key else b""
        except Exception as exc:  # noqa: BLE001 - any storage error fails this file only
            log.warning(
                "onboarding_file_load_failed", file_id=str(file_id), error=type(exc).__name__
            )
            data = b""
        return _Claimed(job=replace(job, data=data), attempts=attempts)

    async def _reclaim_stale(
        self, ctx: TenantContext, repos: OnboardingRepositories, file_id: uuid.UUID
    ) -> bool:
        """A file left `reading` by a crashed worker for longer than `stale_after` is queued
        again (the redelivery then claims it), or failed once it used its attempts. True when
        it was failed here. Takes the batch lock before the file's, as `_store` does, so the
        last file to finish (here or there) always sees the others done."""
        found = await repos.files.get(file_id)
        if found is None or found.status != FileStatus.READING:
            return False
        await repos.imports.get_locked(found.onboarding_import_id)
        row = await repos.files.get_for_update(file_id)
        if row is None:  # pragma: no cover - read just above
            return False
        await repos.files.refresh(row)  # as committed now that the locks are held
        if row.status != FileStatus.READING:
            return False
        if row.updated_at > clock.now() - self._stale_after:
            return False
        if row.attempts < self._max_attempts:
            row.status = FileStatus.QUEUED.value
            await repos.files.flush()
            log.info("onboarding_file_requeued", file_id=str(file_id), attempts=row.attempts)
            return False
        await self._finish(
            ctx,
            repos,
            row,
            HandlerResult(status=FileStatus.FAILED, reason=FileReason.READ_FAILED),
            proposals=(),
        )
        return True

    async def _run(self, job: FileJob) -> tuple[HandlerResult, tuple[RawProposal, ...]]:
        handler = self._handlers.for_kind(job.source_kind)
        if handler is None or not job.data:
            return _read_failed(), ()
        try:
            result = await handler(job)
            if result.status not in _DONE:
                raise ValueError(f"handler returned status {result.status}")
            proposals = tuple(result.proposals)
            if job.source_kind in _DOCUMENTS and result.pages:
                proposals += tuple(
                    propose_company_facts(
                        result.pages,
                        home_country=job.home_country,
                        company_names=job.company_names,
                    )
                )
        except Exception as exc:  # noqa: BLE001 - a handler never fails the task
            log.warning(
                "onboarding_handler_failed",
                file_id=str(job.file_id),
                source_kind=job.source_kind.value,
                error=type(exc).__name__,
            )
            return _read_failed(), ()
        return result, proposals

    async def _store(
        self,
        ctx: TenantContext,
        claimed: _Claimed,
        outcome: tuple[HandlerResult, tuple[RawProposal, ...]],
    ) -> FileStatus:
        result, proposals = outcome
        job = claimed.job
        async with onboarding_repositories(ctx, self._sessions) as repos:
            # The batch lock orders the last files' writes: one of them sees nothing left.
            await repos.imports.get_locked(job.onboarding_import_id)
            row = await repos.files.get_for_update(job.file_id)
            if row is None:  # pragma: no cover - files are never deleted
                return FileStatus.FAILED
            if row.status != FileStatus.READING or row.attempts != claimed.attempts:
                # Reclaimed meanwhile (taken for stale and redelivered): the newer attempt owns
                # the file; writing here would duplicate its proposals and its cost.
                log.info(
                    "onboarding_result_dropped",
                    file_id=str(job.file_id),
                    attempts=claimed.attempts,
                    current=row.attempts,
                )
                return FileStatus(row.status)
            await self._finish(ctx, repos, row, result, proposals=proposals)
            return FileStatus(row.status)

    async def _finish(
        self,
        ctx: TenantContext,
        repos: OnboardingRepositories,
        row: OnboardingImportFile,
        result: HandlerResult,
        *,
        proposals: tuple[RawProposal, ...],
    ) -> None:
        """Write the outcome, the raw proposals and the cost; queue consolidation when this was
        the batch's last file. Runs in the caller's transaction (batch lock held or not needed)."""
        cost = max(result.cost_usd, Decimal(0))
        row.status = result.status.value
        row.reason = result.reason.value if result.reason else None
        row.doc_type = result.facts.doc_type if result.facts else None
        row.facts = result.facts.as_json() if result.facts else {}
        row.page_count = result.page_count
        row.proposals_count = len(proposals)
        row.ai_run_ids = list(result.ai_run_ids)
        row.cost_usd = cost
        row.import_id = result.import_id
        row.read_at = clock.now()
        if proposals:
            await repos.proposals.add_many([_proposal(row, p) for p in proposals])
        if cost:
            await repos.imports.add_cost(row.onboarding_import_id, cost)
        await repos.files.flush()
        await repos.audit.record(
            ctx,
            action=AuditAction.UPDATE,
            subject_type=SUBJECT_IMPORT,
            subject_id=row.onboarding_import_id,
            summary=copy.ONBOARDING_IMPORT["audit.file_read"].format(
                filename=row.filename, status=row.status
            )[:500],
        )
        await repos.events.append(
            ctx,
            type="onboarding_import.file_read",
            subject_type=SUBJECT_IMPORT,
            subject_id=row.onboarding_import_id,
            payload={
                "file_id": str(row.id),
                "status": row.status,
                "reason": row.reason,
                "proposals": len(proposals),
            },
        )
        counts = await repos.files.counts(row.onboarding_import_id)
        if not any(counts[s] for s in _ACTIVE):
            self._queue_consolidation(ctx, repos, row.onboarding_import_id)

    def _queue_consolidation(
        self, ctx: TenantContext, repos: OnboardingRepositories, onboarding_import_id: uuid.UUID
    ) -> None:
        queue = self._queue

        async def send() -> None:
            await queue.enqueue(
                CONSOLIDATE_TASK,
                ctx,
                {"onboarding_import_id": str(onboarding_import_id)},
                queue=TaskQueueName.AI_FAST,
            )

        after_commit(repos.files.db, send)

    # ---------------------------------------------------------------- consolidate

    async def consolidate(
        self, ctx: TenantContext, onboarding_import_id: uuid.UUID
    ) -> ConsolidationSummary:
        """Fold the raw proposals (#689; incremental, so it runs again as files finish), then
        tell the batch's watchers it is ready to review."""
        system = system_context(ctx)
        summary = await consolidate(system, self._sessions, onboarding_import_id)
        async with onboarding_repositories(system, self._sessions) as repos:
            await repos.audit.record(
                system,
                action=AuditAction.UPDATE,
                subject_type=SUBJECT_IMPORT,
                subject_id=onboarding_import_id,
                summary=copy.ONBOARDING_IMPORT["audit.consolidated"],
            )
            await repos.events.append(
                system,
                type="onboarding_import.ready",
                subject_type=SUBJECT_IMPORT,
                subject_id=onboarding_import_id,
                payload=summary._asdict(),
            )
        return summary


def _read_failed() -> HandlerResult:
    return HandlerResult(status=FileStatus.FAILED, reason=FileReason.READ_FAILED)


def _confidence(values: Mapping[str, float]) -> Decimal | None:
    """The lowest field confidence, clamped to 0..1; None without any."""
    if not values:
        return None
    lowest = min(min(max(float(v), 0.0), 1.0) for v in values.values())
    return Decimal(str(round(lowest, 3)))


def _proposal(row: OnboardingImportFile, p: RawProposal) -> OnboardingProposal:
    return OnboardingProposal(
        tenant_id=row.tenant_id,
        onboarding_import_id=row.onboarding_import_id,
        file_id=row.id,
        kind=p.kind.value,
        status=ProposalStatus.RAW.value,
        source=p.source.value,
        values=dict(p.values),
        edits={},
        evidence=[
            {"file_id": str(row.id), "page": e.page, "field": e.field, "quote": e.quote}
            for e in p.evidence
        ],
        field_confidence=dict(p.field_confidence),
        confidence=_confidence(p.field_confidence),
        errors=[],
        warnings=[],
        edited_fields=[],
    )
