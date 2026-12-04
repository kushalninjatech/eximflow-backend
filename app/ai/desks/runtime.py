"""The desk runtime: one short, stateless turn per case at a time (ADR 0210 §4.2, ADR 0211).

A turn runs in three steps, and no database transaction is open across a model call:

1. **Plan** (one short read transaction): check the case is active, the desk's switch is on and
   today's cap isn't reached; read the snapshot; build open items and candidates.
2. **Select** (no transaction): take every item's candidate in default order when no item has a
   choice, or when the case's budget is used up; otherwise ask the desk's selector task, whose
   answer is checked against the ids offered.
3. **Execute and record** (one transaction, the case row locked): run each chosen candidate
   through the gates (`AIGateway` at the snapshot's versions, `ApprovalService.propose`, the job
   queue after commit), then append the turn, update the case's open items and next wake, and
   emit `desk.turn.completed`. A record changed since the snapshot (`StaleRecordError`) undoes
   everything the turn did and the turn ends `stale`; the runner re-plans at once.

The plan is recomputed from Postgres each turn, so it can't drift and no model can edit it; the
turn log is append-only. Long-lived state is the case row, never a model's context.
"""

from __future__ import annotations

import uuid
from collections.abc import Awaitable, Callable, Mapping, Sequence
from dataclasses import dataclass, field
from datetime import datetime, timedelta
from decimal import Decimal
from typing import Any

from pydantic import JsonValue, ValidationError

from app.ai.desks.base import CaseRef, Desk, LinkSpec
from app.ai.desks.candidates import (
    AskPerson,
    CandidateType,
    OpenItem,
    PlanError,
    ProposeApproval,
    StartJob,
    SubmitCommand,
    Wait,
    check_plan,
    recorded,
)
from app.ai.desks.history import done_after
from app.ai.desks.registry import DeskRegistry
from app.ai.desks.selection import (
    Choice,
    DeskSelector,
    SelectionError,
    SelectionRequest,
    check_selection,
    default_selection,
    needs_model,
    selector_input,
)
from app.ai.desks.snapshot import Snapshot
from app.ai.schemas.desk_selection import DeskSelection
from app.clients.queue.base import TaskQueue
from app.core import clock, copy
from app.core.approval_constants import RiskFlag
from app.core.constants import AuditAction
from app.core.desk_constants import (
    COALESCE_WINDOW,
    DESK_CASE_SUBJECT,
    MAX_TURNS_PER_DAY,
    SNAPSHOT_MAX_CHARS,
    TURN_BUDGET_USD,
    CandidateOutcome,
    DeskCaseStatus,
    DeskKey,
    Provenance,
    SelectionSource,
    TurnStatus,
    TurnTrigger,
)
from app.core.exceptions import AppError
from app.core.ids import new_id
from app.core.logging import get_logger
from app.core.tenancy import TenantContext
from app.db.session import DbSession, SessionMaker, tenant_session
from app.models.desk import DeskCase, DeskTurn
from app.repositories.approval import ApprovalRepositories
from app.repositories.desk import DeskRepositories
from app.schemas.approval import ProposalCreate
from app.services.ai_feature_service import feature_enabled
from app.services.ai_gateway import (
    AIActor,
    AICommandRegistry,
    AIGateway,
    CommandNotAllowedError,
    StaleRecordError,
    VersionBook,
    commands,
)
from app.services.approval_service import ApprovalService, ApprovalSettings

log = get_logger("desks.runtime")

DEFAULT_RETRY = timedelta(seconds=60)


@dataclass(frozen=True)
class DeskRuntimeSettings:
    coalesce: timedelta = COALESCE_WINDOW
    max_turns_per_day: int = MAX_TURNS_PER_DAY
    turn_budget_usd: Decimal = TURN_BUDGET_USD
    snapshot_max_chars: int = SNAPSHOT_MAX_CHARS


@dataclass(frozen=True)
class TurnOutcome:
    case_id: uuid.UUID
    # None when no turn ran or was recorded (case missing, paused, closed, switched off).
    turn_id: uuid.UUID | None
    status: TurnStatus | None
    reason: str | None = None
    # A stale turn: re-plan at once from a fresh snapshot.
    replan: bool = False
    results: tuple[dict[str, JsonValue], ...] = ()
    selection_source: SelectionSource = SelectionSource.NONE


class _Scope:
    """`DeskScope` over the turn's read transaction."""

    def __init__(self, ctx: TenantContext, repos: DeskRepositories) -> None:
        self._ctx = ctx
        self._repos = repos

    @property
    def ctx(self) -> TenantContext:
        return self._ctx

    def repo[R](self, factory: Callable[[DbSession], R]) -> R:
        return self._repos.repo(factory)


@dataclass
class _Plan:
    desk: Desk
    case: CaseRef
    turn_id: uuid.UUID
    trigger: TurnTrigger
    trigger_ref: dict[str, JsonValue]
    started: datetime
    budget: Decimal
    spent: Decimal
    snapshot: Snapshot
    items: list[OpenItem]
    candidates: list[CandidateType]
    links: Sequence[LinkSpec]
    done: bool
    # The selector's run, when a model chose (proposals point at it: hard rule 5).
    ai_run_id: uuid.UUID | None = None


@dataclass
class _Selected:
    status: TurnStatus
    source: SelectionSource
    choices: list[Choice] = field(default_factory=list)
    selection: DeskSelection | None = None
    reason: str | None = None
    ai_run_id: uuid.UUID | None = None
    cost: Decimal = Decimal(0)
    retry_after: timedelta | None = None


def day_start(at: datetime) -> datetime:
    return at.replace(hour=0, minute=0, second=0, microsecond=0)


def month_start(at: datetime) -> datetime:
    return day_start(at).replace(day=1)


def _result(
    candidate: CandidateType,
    outcome: CandidateOutcome,
    *,
    detail: str | None = None,
    ref: uuid.UUID | None = None,
) -> dict[str, JsonValue]:
    return {
        "candidate_id": candidate.id,
        "item_key": candidate.item_key,
        "kind": candidate.kind,
        "outcome": outcome.value,
        "detail": detail,
        "ref": str(ref) if ref else None,
    }


def _error_code(exc: AppError) -> str:
    code = (exc.details or {}).get("code")
    return str(code) if code else exc.error_class.value


class DeskRuntime:
    def __init__(
        self,
        sessions: SessionMaker,
        *,
        registry: DeskRegistry,
        selector: DeskSelector | None,
        queue: TaskQueue,
        command_registry: AICommandRegistry | None = None,
        approvals: ApprovalSettings | None = None,
        settings: DeskRuntimeSettings | None = None,
    ) -> None:
        self._sessions = sessions
        self._registry = registry
        self._selector = selector
        self._queue = queue
        self._commands = command_registry or commands
        self._approvals = approvals or ApprovalSettings.from_config()
        self._settings = settings or DeskRuntimeSettings()

    # ================================================================ a turn

    async def run_turn(
        self,
        ctx: TenantContext,
        case_id: uuid.UUID,
        *,
        trigger: TurnTrigger,
        trigger_ref: Mapping[str, JsonValue] | None = None,
    ) -> TurnOutcome:
        turn_id = new_id()
        started = clock.now()
        ref: dict[str, JsonValue] = dict(trigger_ref or {})
        try:
            plan = await self._plan(ctx, case_id, turn_id, trigger, ref, started)
        except Exception as exc:  # a desk's bug must not take the worker down
            log.exception("desk_plan_failed", case_id=str(case_id))
            reason = exc.code if isinstance(exc, PlanError) else "plan_failed"
            return await self._record_failure(ctx, case_id, turn_id, trigger, ref, started, reason)
        if isinstance(plan, TurnOutcome):
            return plan
        # No transaction is open from here until `_execute` opens its own.
        selected = await self._select(ctx, plan)
        return await self._execute(ctx, plan, selected)

    async def request_wake(
        self, ctx: TenantContext, case_id: uuid.UUID, *, at: datetime, trigger: TurnTrigger
    ) -> None:
        async with tenant_session(ctx, self._sessions) as session:
            await DeskRepositories.on(session).wakes.request(
                tenant_id=ctx.tenant_id,
                case_id=case_id,
                at=at,
                payload={"trigger": trigger.value},
            )

    # ---------------------------------------------------------------- 1. plan

    async def _plan(
        self,
        ctx: TenantContext,
        case_id: uuid.UUID,
        turn_id: uuid.UUID,
        trigger: TurnTrigger,
        ref: dict[str, JsonValue],
        now: datetime,
    ) -> _Plan | TurnOutcome:
        async with tenant_session(ctx, self._sessions) as session:
            repos = DeskRepositories.on(session)
            case = await repos.cases.get(case_id)
            if case is None:
                return TurnOutcome(case_id, None, None, "not_found")
            desk = self._registry.get(case.desk)
            if desk is None:
                return TurnOutcome(case_id, None, None, "desk_unavailable")
            if case.status != DeskCaseStatus.ACTIVE.value:
                return TurnOutcome(case_id, None, None, case.status)
            if not await feature_enabled(repos.features, desk.feature):
                return TurnOutcome(case_id, None, None, "feature_off")
            today = day_start(now)
            if await repos.turns.ran_since(case.id, today) >= self._settings.max_turns_per_day:
                return await self._daily_cap(ctx, repos, case, desk, turn_id, trigger, ref, now)
            spent = await repos.turns.cost_since(case.id, month_start(now))
            ref_case = CaseRef(
                id=case.id,
                tenant_id=case.tenant_id,
                desk=DeskKey(case.desk),
                subject_type=case.subject_type,
                subject_id=case.subject_id,
            )
            scope = _Scope(ctx, repos)
            snapshot = await desk.snapshot(scope, ref_case, now=now)
            links = await desk.links(scope, ref_case)
            items = desk.open_items(snapshot, now=now)
            candidates = desk.candidates(snapshot, items, now=now)
            check_plan(items, candidates)
            return _Plan(
                desk=desk,
                case=ref_case,
                turn_id=turn_id,
                trigger=trigger,
                trigger_ref=ref,
                started=now,
                budget=case.budget_usd_month,
                spent=spent,
                snapshot=snapshot,
                items=items,
                candidates=candidates,
                links=links,
                done=desk.done(snapshot),
            )

    async def _daily_cap(
        self,
        ctx: TenantContext,
        repos: DeskRepositories,
        case: DeskCase,
        desk: Desk,
        turn_id: uuid.UUID,
        trigger: TurnTrigger,
        ref: dict[str, JsonValue],
        now: datetime,
    ) -> TurnOutcome:
        """At most `max_turns_per_day` turns run per case per UTC day; one `skipped` turn says
        so, and the case looks again at the start of the next day."""
        tomorrow = day_start(now) + timedelta(days=1)
        await repos.wakes.request(
            tenant_id=ctx.tenant_id,
            case_id=case.id,
            at=tomorrow,
            payload={"trigger": TurnTrigger.TIMER.value},
            replace=True,
        )
        if await repos.turns.skipped_since(case.id, day_start(now), "daily_cap"):
            return TurnOutcome(case.id, None, TurnStatus.SKIPPED, "daily_cap")
        locked = await repos.cases.get_locked(case.id)
        assert locked is not None
        await self._append(
            repos,
            locked,
            DeskTurn(
                id=turn_id,
                created_at=now,
                tenant_id=ctx.tenant_id,
                case_id=case.id,
                desk=desk.key.value,
                seq=locked.turn_count + 1,
                trigger=trigger.value,
                trigger_ref=ref,
                status=TurnStatus.SKIPPED.value,
                status_reason="daily_cap",
                started_at=now,
                finished_at=clock.now(),
            ),
            open_items=None,
            next_wake=tomorrow,
            actor=AIActor(desk=desk.key, case_id=case.id, turn_id=turn_id),
        )
        return TurnOutcome(case.id, turn_id, TurnStatus.SKIPPED, "daily_cap")

    # ---------------------------------------------------------------- 2. select

    async def _select(self, ctx: TenantContext, plan: _Plan) -> _Selected:
        if plan.done:
            return _Selected(TurnStatus.COMPLETED, SelectionSource.NONE)
        if not plan.candidates:
            return _Selected(TurnStatus.COMPLETED, SelectionSource.NONE)
        if not needs_model(plan.candidates):
            return self._default(plan, reason=None)
        ceiling = self._selector.ceiling_usd(plan.desk) if self._selector else None
        if self._selector is None or ceiling is None:
            return self._default(plan, reason="no_selector")
        if ceiling > self._settings.turn_budget_usd or plan.spent + ceiling > plan.budget:
            return self._default(plan, reason="over_budget")
        request = SelectionRequest(
            desk=plan.desk,
            case=plan.case,
            turn_id=plan.turn_id,
            snapshot=plan.snapshot,
            items=plan.items,
            candidates=plan.candidates,
            now=plan.started,
        )
        if len(selector_input(request)) > self._settings.snapshot_max_chars:
            return self._default(plan, reason="snapshot_too_large")
        result = await self._selector.select(ctx, request)
        base = _Selected(
            TurnStatus.COMPLETED,
            SelectionSource.MODEL,
            selection=result.selection,
            ai_run_id=result.ai_run_id,
            cost=result.cost_usd,
            reason=result.reason,
        )
        match result.status:
            case "disabled":
                base.status, base.reason = TurnStatus.SKIPPED, "feature_off"
                return base
            case "deferred":
                base.status = TurnStatus.DEFERRED
                base.retry_after = timedelta(seconds=result.retry_after_s or 60)
                return base
            case "needs_review":
                base.status = TurnStatus.NEEDS_REVIEW
                return base
        assert result.selection is not None
        try:
            base.choices = check_selection(
                result.selection, plan.items, plan.candidates, now=plan.started
            )
        except SelectionError as exc:
            log.warning("desk_selection_refused", case_id=str(plan.case.id), code=exc.code)
            base.status, base.reason = TurnStatus.NEEDS_REVIEW, exc.code
            return base
        base.reason = None
        return base

    def _default(self, plan: _Plan, *, reason: str | None) -> _Selected:
        selection = default_selection(plan.items, plan.candidates)
        return _Selected(
            TurnStatus.COMPLETED,
            SelectionSource.DEFAULT,
            choices=check_selection(selection, plan.items, plan.candidates, now=plan.started),
            selection=selection,
            reason=reason,
        )

    # ---------------------------------------------------------------- 3. execute and record

    async def _execute(self, ctx: TenantContext, plan: _Plan, selected: _Selected) -> TurnOutcome:
        actor = AIActor(desk=plan.desk.key, case_id=plan.case.id, turn_id=plan.turn_id)
        async with tenant_session(ctx, self._sessions) as session:
            repos = DeskRepositories.on(session)
            case = await repos.cases.get_locked(plan.case.id)
            if case is None:
                return TurnOutcome(plan.case.id, None, None, "not_found")
            status, reason = selected.status, selected.reason
            if case.status != DeskCaseStatus.ACTIVE.value:
                status, reason = TurnStatus.SKIPPED, case.status
            elif not await feature_enabled(repos.features, plan.desk.feature):
                status, reason = TurnStatus.SKIPPED, "feature_off"
            results: list[dict[str, JsonValue]] = []
            jobs: list[StartJob] = []
            if status is TurnStatus.COMPLETED:
                plan.ai_run_id = selected.ai_run_id
                status, reason, results, jobs = await self._run_choices(
                    ctx, session, plan, selected.choices, actor, reason
                )
            if status is not TurnStatus.STALE:
                for link in plan.links:
                    await repos.links.link(
                        tenant_id=ctx.tenant_id,
                        case_id=case.id,
                        subject_type=link.subject_type,
                        subject_id=link.subject_id,
                        role=link.role,
                    )
            next_wake = self._next_wake(plan, selected, status)
            close = plan.done and status is TurnStatus.COMPLETED
            turn = DeskTurn(
                id=plan.turn_id,
                created_at=plan.started,
                tenant_id=ctx.tenant_id,
                case_id=case.id,
                desk=plan.desk.key.value,
                seq=case.turn_count + 1,
                trigger=plan.trigger.value,
                trigger_ref=plan.trigger_ref,
                status=status.value,
                status_reason=reason,
                snapshot_hash=plan.snapshot.hash(),
                record_versions=[v.model_dump(mode="json") for v in plan.snapshot.versions],
                items=[i.model_dump(mode="json") for i in plan.items],
                candidates=[recorded(c) for c in plan.candidates],
                selection=selected.selection.model_dump(mode="json")
                if selected.selection
                else None,
                selection_source=selected.source.value,
                results=results,
                ai_run_id=selected.ai_run_id,
                cost_usd=selected.cost,
                started_at=plan.started,
                finished_at=clock.now(),
            )
            open_items = None if status is TurnStatus.STALE else turn.items
            await self._append(
                repos, case, turn, open_items=open_items, next_wake=next_wake, actor=actor
            )
            if close:
                await self._close(ctx, repos, case, actor)
            for job in jobs:
                repos.cases.after_commit(self._enqueue(ctx, plan.case.id, job))
        return TurnOutcome(
            case_id=plan.case.id,
            turn_id=plan.turn_id,
            status=status,
            reason=reason,
            replan=status is TurnStatus.STALE,
            results=tuple(results),
            selection_source=selected.source,
        )

    async def _run_choices(
        self,
        ctx: TenantContext,
        session: DbSession,
        plan: _Plan,
        choices: Sequence[Choice],
        actor: AIActor,
        reason: str | None,
    ) -> tuple[TurnStatus, str | None, list[dict[str, JsonValue]], list[StartJob]]:
        """Run the chosen candidates through the gates. Everything a turn does is undone
        together when a record turns out stale."""
        versions = VersionBook(
            (v.subject_type, v.subject_id, v.version) for v in plan.snapshot.versions
        )
        gateway = AIGateway(ctx.tenant_id, session, registry=self._commands)
        approvals = ApprovalService(
            actor.context(ctx.tenant_id), ApprovalRepositories.on(session), settings=self._approvals
        )
        results: list[dict[str, JsonValue]] = []
        jobs: list[StartJob] = []
        chosen = {c.candidate.item_key for c in choices}
        try:
            async with session.begin_nested():
                for choice in choices:
                    results.append(
                        await self._run_one(
                            session, plan, choice, actor, versions, gateway, approvals, jobs
                        )
                    )
        except StaleRecordError as exc:
            log.info("desk_turn_stale", case_id=str(plan.case.id), record=exc.subject_type)
            kept = (CandidateOutcome.WAITING.value, CandidateOutcome.DEFERRED.value)
            undone = [
                r if r["outcome"] in kept else {**r, "outcome": CandidateOutcome.ROLLED_BACK.value}
                for r in results
            ]
            return TurnStatus.STALE, "stale_record", undone, []
        for item in plan.items:
            if item.key not in chosen and any(c.item_key == item.key for c in plan.candidates):
                results.append(
                    {
                        "candidate_id": None,
                        "item_key": item.key,
                        "kind": None,
                        "outcome": CandidateOutcome.NOT_SELECTED.value,
                        "detail": None,
                        "ref": None,
                    }
                )
        return TurnStatus.COMPLETED, reason, results, jobs

    async def _run_one(
        self,
        session: DbSession,
        plan: _Plan,
        choice: Choice,
        actor: AIActor,
        versions: VersionBook,
        gateway: AIGateway,
        approvals: ApprovalService,
        jobs: list[StartJob],
    ) -> dict[str, JsonValue]:
        candidate = choice.candidate
        if choice.defer_until is not None:
            return _result(
                candidate, CandidateOutcome.DEFERRED, detail=choice.defer_until.isoformat()
            )
        dedupe = f"{actor.dedupe_prefix}{candidate.id}"
        try:
            match candidate:
                case Wait():
                    return _result(candidate, CandidateOutcome.WAITING, detail=candidate.reason)
                case SubmitCommand():
                    done = await gateway.submit(
                        actor,
                        candidate.command,
                        candidate.args,
                        versions=versions,
                        allowed=plan.desk.commands,
                        dedupe_key=dedupe,
                    )
                    outcome = CandidateOutcome.DONE if done.changed else CandidateOutcome.UNCHANGED
                    return _result(candidate, outcome, ref=done.ref_id)
                case AskPerson():
                    done = await gateway.submit(
                        actor,
                        plan.desk.ask_command,
                        plan.desk.ask_args(plan.case, candidate),
                        versions=versions,
                        allowed=plan.desk.commands,
                        dedupe_key=dedupe,
                    )
                    outcome = CandidateOutcome.DONE if done.changed else CandidateOutcome.UNCHANGED
                    return _result(candidate, outcome, ref=done.ref_id)
                case ProposeApproval():
                    proposal = self._proposal(plan, candidate, actor, dedupe)
                    async with session.begin_nested():
                        proposed = await approvals.propose(proposal)
                    return _result(
                        candidate,
                        CandidateOutcome.PROPOSED,
                        detail=proposed.route.value,
                        ref=proposed.approval.id,
                    )
                case StartJob():
                    if candidate.job not in plan.desk.jobs:
                        return _result(
                            candidate, CandidateOutcome.REFUSED, detail="job_not_allowed"
                        )
                    jobs.append(candidate)
                    return _result(candidate, CandidateOutcome.ENQUEUED, detail=candidate.job)
        except StaleRecordError:
            raise
        except CommandNotAllowedError as exc:
            return _result(candidate, CandidateOutcome.REFUSED, detail=_error_code(exc))
        except AppError as exc:
            log.info("desk_candidate_failed", candidate=candidate.id, code=_error_code(exc))
            return _result(candidate, CandidateOutcome.FAILED, detail=_error_code(exc))
        except ValidationError:
            log.warning("desk_candidate_invalid", candidate=candidate.id)
            return _result(candidate, CandidateOutcome.FAILED, detail="invalid")
        raise AssertionError("unknown candidate kind")  # pragma: no cover

    def _proposal(
        self, plan: _Plan, candidate: ProposeApproval, actor: AIActor, dedupe: str
    ) -> ProposalCreate:
        draft = candidate.proposal
        flags = list(draft.risk_flags)
        # A candidate triggered by what a reader took from outside the company always goes to a
        # person until earned-autonomy gates can tell which actions may still run (ADR 0213).
        if (
            candidate.trigger_provenance is Provenance.AI_UNTRUSTED_INPUT
            and RiskFlag.UNTRUSTED_CONTEXT.value not in flags
        ):
            flags.append(RiskFlag.UNTRUSTED_CONTEXT.value)
        return ProposalCreate.model_validate(
            {
                **draft.model_dump(exclude={"risk_flags", "recipient_contact_ids"}),
                "recipient_contact_ids": list(draft.recipient_contact_ids),
                "risk_flags": flags,
                "automation": plan.desk.automation,
                "ai_run_id": plan.ai_run_id,
                "dedupe_key": dedupe[:200],
                "desk_case_id": plan.case.id,
                "desk_turn_id": plan.turn_id,
            }
        )

    def _enqueue(
        self, ctx: TenantContext, case_id: uuid.UUID, job: StartJob
    ) -> Callable[[], Awaitable[None]]:
        async def run() -> None:
            await self._queue.enqueue(
                job.job, ctx, {**job.payload, "desk_case_id": str(case_id)}, queue=job.queue
            )

        return run

    def _next_wake(self, plan: _Plan, selected: _Selected, status: TurnStatus) -> datetime | None:
        now = plan.started
        if plan.done and status is TurnStatus.COMPLETED:
            return None
        times = [i.deadline for i in plan.items if i.deadline is not None and i.deadline > now]
        times += [c.defer_until for c in selected.choices if c.defer_until is not None]
        times += [
            c.candidate.until
            for c in selected.choices
            if isinstance(c.candidate, Wait) and c.candidate.until and c.candidate.until > now
        ]
        if status is TurnStatus.DEFERRED:
            times.append(clock.now() + (selected.retry_after or DEFAULT_RETRY))
        return min(times) if times else None

    async def _append(
        self,
        repos: DeskRepositories,
        case: DeskCase,
        turn: DeskTurn,
        *,
        open_items: list[dict[str, Any]] | None,
        next_wake: datetime | None,
        actor: AIActor,
    ) -> None:
        await repos.turns.append(turn)
        case.turn_count = turn.seq
        case.last_turn_id = turn.id
        case.last_turn_at = turn.finished_at
        case.last_turn_status = turn.status
        if open_items is not None:
            case.done_items = done_after(
                previous=case.open_items,
                current=open_items,
                done=case.done_items,
                at=turn.finished_at,
                turn_id=turn.id,
            )
            case.open_items = open_items
        if next_wake is not None:
            case.next_wake_at = await repos.wakes.request(
                tenant_id=case.tenant_id,
                case_id=case.id,
                at=next_wake,
                payload={"trigger": TurnTrigger.TIMER.value},
            )
        else:
            pending = await repos.wakes.pending(case.id)
            case.next_wake_at = pending[0] if pending else None
        case.version += 1
        await repos.cases.flush()
        status = TurnStatus(turn.status)
        desk = copy.DESK_NAMES[case.desk]
        line = copy.DESK_ACTIVITY["turn"].format(
            desk=desk, status=copy.DESK_TURN_STATUS_LABELS[status.value].lower()
        )
        await repos.events.append(
            actor.context(case.tenant_id),
            type="desk.turn.completed",
            subject_type=DESK_CASE_SUBJECT,
            subject_id=case.id,
            payload={
                "turn_id": str(turn.id),
                "seq": turn.seq,
                "desk": case.desk,
                "status": status.value,
                "reason": turn.status_reason,
                "subject_type": case.subject_type,
                "subject_id": str(case.subject_id),
                "line": line,
            },
        )

    async def _close(
        self, ctx: TenantContext, repos: DeskRepositories, case: DeskCase, actor: AIActor
    ) -> None:
        case.status = DeskCaseStatus.CLOSED.value
        case.closed_at = clock.now()
        case.next_wake_at = None
        case.version += 1
        await repos.wakes.cancel(case.id)
        await repos.cases.flush()
        line = copy.DESK_ACTIVITY["closed"].format(desk=copy.DESK_NAMES[case.desk])
        ai_ctx = actor.context(ctx.tenant_id)
        await repos.audit.record(
            ai_ctx,
            action=AuditAction.UPDATE.value,
            subject_type=DESK_CASE_SUBJECT,
            subject_id=case.id,
            summary=line,
            changes={"status": {"from": DeskCaseStatus.ACTIVE.value, "to": case.status}},
        )
        await repos.events.append(
            ai_ctx,
            type="desk_case.closed",
            subject_type=DESK_CASE_SUBJECT,
            subject_id=case.id,
            payload={"desk": case.desk, "line": line},
        )

    async def _record_failure(
        self,
        ctx: TenantContext,
        case_id: uuid.UUID,
        turn_id: uuid.UUID,
        trigger: TurnTrigger,
        ref: dict[str, JsonValue],
        started: datetime,
        reason: str,
    ) -> TurnOutcome:
        """A desk failed to plan: record a `failed` turn in a fresh transaction. The case keeps
        its pending wake; the next change to the record wakes it too."""
        async with tenant_session(ctx, self._sessions) as session:
            repos = DeskRepositories.on(session)
            case = await repos.cases.get_locked(case_id)
            if case is None:
                return TurnOutcome(case_id, None, TurnStatus.FAILED, reason)
            actor = AIActor(desk=DeskKey(case.desk), case_id=case.id, turn_id=turn_id)
            await self._append(
                repos,
                case,
                DeskTurn(
                    id=turn_id,
                    created_at=started,
                    tenant_id=ctx.tenant_id,
                    case_id=case.id,
                    desk=case.desk,
                    seq=case.turn_count + 1,
                    trigger=trigger.value,
                    trigger_ref=ref,
                    status=TurnStatus.FAILED.value,
                    status_reason=reason[:64],
                    started_at=started,
                    finished_at=clock.now(),
                ),
                open_items=None,
                next_wake=None,
                actor=actor,
            )
        return TurnOutcome(case_id, turn_id, TurnStatus.FAILED, reason)
