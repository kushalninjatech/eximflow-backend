"""AI activity (screens AI-13): what the AI did, on any record and across the workspace.

Read-only. Built from `ai_runs`, `llm_calls` and the rows that reference a run (approvals, desk
turns, audit rows, documents, shadow runs). Nothing is derived from model output: `input_refs`
and `output` never leave this module, and a run's `error` is reduced to a short code.

- `job` is the feature key of the run's task in `tasks.yaml`, or `<desk>_desk` for a desk's
  selector run. `summary` is a fixed label per task plus the subject's reference.
- `outcome` is the people's view: the approval's fate when the run proposed one, else whether it
  wrote data, was measured in shadow, failed or needed review, else nothing.
- Filters on what a run led to (`outcome`, `desk`, `mode`, a desk `job`) are applied after the
  batched look-ups, scanning the newest runs in batches; a page can then be shorter than `limit`
  while `next_cursor` is still set (the scan stopped early): keep paging until it is null.
"""

from __future__ import annotations

import re
import uuid
from collections import defaultdict
from collections.abc import Callable, Mapping, Sequence
from dataclasses import dataclass
from datetime import datetime
from decimal import Decimal
from typing import Any

from app.ai.router.config import RouterConfig, get_router_config
from app.core import copy
from app.core.approval_constants import ApprovalStatus
from app.core.constants import AIRunStatus
from app.core.desk_constants import DeskKey
from app.core.exceptions import BadRequestError, NotFoundError
from app.core.pagination import clamp_limit, decode_cursor, encode_cursor
from app.models.ai_run import AIRun, LLMCall
from app.repositories.ai_run import AIRunViewRepository, ApprovalLink, DeskTurnLink
from app.schemas.ai_run_views import (
    AIRunDetailRead,
    AIRunLinks,
    AIRunMode,
    AIRunOutcome,
    AIRunPage,
    AIRunSubject,
    AIRunSummaryRead,
    LLMCallSummaryRead,
)

DESK_JOB_SUFFIX = "_desk"
# Runs scanned per batch when a filter needs what a run led to, and how many batches one request
# may scan before it hands back a cursor to continue from.
SCAN_BATCH = 200
SCAN_BATCHES = 10
SHORT_CODE = re.compile(r"^[a-z0-9][a-z0-9_.\-]{0,63}$")
GENERIC_ERROR = "error"

APPROVAL_OUTCOMES: Mapping[str, AIRunOutcome] = {
    ApprovalStatus.PENDING.value: AIRunOutcome.WAITING,
    ApprovalStatus.APPROVED.value: AIRunOutcome.APPROVED,
    ApprovalStatus.EDITED_AND_APPROVED.value: AIRunOutcome.EDITED,
    ApprovalStatus.REJECTED.value: AIRunOutcome.REJECTED,
    # An automatic action undone inside its undo window (the outbox item is cancelled with it).
    ApprovalStatus.CANCELLED.value: AIRunOutcome.UNDONE,
    ApprovalStatus.EXPIRED.value: AIRunOutcome.EXPIRED,
}

# `input_refs` keys that name the record a run is about, as `<type>_id`.
SUBJECT_REF_KEYS: Mapping[str, str] = {
    "shipment_id": "shipment",
    "sales_order_id": "sales_order",
    "purchase_order_id": "purchase_order",
    "quotation_id": "quotation",
    "requirement_id": "requirement",
}


# ---------------------------------------------------------------- pure mapping


def job_of(task: str, desk: str | None, config: RouterConfig) -> str:
    """The feature the run's task belongs to, or `<desk>_desk` for a desk's selector run."""
    if desk is not None:
        return f"{desk}{DESK_JOB_SUFFIX}"
    spec = config.tasks.get(task)
    if spec is not None and spec.feature is not None:
        return spec.feature.value
    return task


def job_label(job: str) -> str:
    if job.endswith(DESK_JOB_SUFFIX):
        return copy.AI_RUN_DESK_LABELS.get(job.removesuffix(DESK_JOB_SUFFIX), job)
    return copy.AI_FEATURE_NAMES.get(job, job.replace("_", " ").capitalize())


def tasks_of_job(job: str, config: RouterConfig) -> list[str]:
    return sorted(
        name for name, spec in config.tasks.items() if spec.feature and spec.feature.value == job
    )


def outcome_of(
    *, approval_status: str | None, wrote_data: bool, shadow: bool, status: str
) -> AIRunOutcome:
    """What came of a run. A linked approval decides; otherwise what the run itself did."""
    if approval_status is not None and approval_status in APPROVAL_OUTCOMES:
        return APPROVAL_OUTCOMES[approval_status]
    if wrote_data:
        return AIRunOutcome.WROTE_DATA
    if shadow:
        return AIRunOutcome.SHADOW
    if status == AIRunStatus.FAILED.value:
        return AIRunOutcome.FAILED
    if status == AIRunStatus.NEEDS_REVIEW.value:
        return AIRunOutcome.NEEDS_REVIEW
    return AIRunOutcome.NO_ACTION


def subject_ref_of(
    refs: Mapping[str, Any], shipment_id: uuid.UUID | None
) -> tuple[str, uuid.UUID] | None:
    """The record a run is about, from its input references or `shipment_id`."""
    kind, raw = refs.get("subject_type"), refs.get("subject_id")
    if isinstance(kind, str) and isinstance(raw, str) and (found := _uuid(raw)):
        return kind, found
    for key, record_type in SUBJECT_REF_KEYS.items():
        value = refs.get(key)
        if isinstance(value, str) and (found := _uuid(value)):
            return record_type, found
    if shipment_id is not None:
        return "shipment", shipment_id
    return None


def short_error(error: str | None) -> str | None:
    """A short code, or a generic one: provider messages and bodies never go out."""
    if not error:
        return None
    code = error.strip()
    return code if SHORT_CODE.match(code) else GENERIC_ERROR


def money_str(amount: Decimal, *, visible: bool) -> str | None:
    if not visible:
        return None
    return format(amount.normalize(), "f")


def _uuid(raw: str) -> uuid.UUID | None:
    try:
        return uuid.UUID(raw)
    except ValueError:
        return None


# ---------------------------------------------------------------- service


@dataclass(frozen=True)
class AIRunFilters:
    job: str | None = None
    desk: str | None = None
    outcome: AIRunOutcome | None = None
    status: AIRunStatus | None = None
    mode: AIRunMode | None = None
    subject: tuple[str, uuid.UUID] | None = None

    @property
    def derived(self) -> bool:
        """Needs what a run led to (so it is applied after the look-ups)."""
        return bool(
            self.outcome
            or self.desk
            or self.mode
            or (self.job and self.job.endswith(DESK_JOB_SUFFIX))
        )


@dataclass(frozen=True)
class _Linked:
    approvals: Mapping[uuid.UUID, ApprovalLink]
    turns: Mapping[uuid.UUID, DeskTurnLink]
    audits: Mapping[uuid.UUID, int]
    shadows: set[uuid.UUID]
    refs: Mapping[tuple[str, uuid.UUID], str]


class AIRunQueryService:
    def __init__(
        self,
        repo: AIRunViewRepository,
        *,
        costs_visible: bool,
        config: Callable[[], RouterConfig] = get_router_config,
    ) -> None:
        self._repo = repo
        self._costs = costs_visible
        self._config = config

    # ---- reads

    async def list_runs(
        self, filters: AIRunFilters, *, cursor: str | None, limit: int | None
    ) -> AIRunPage:
        size = clamp_limit(limit)
        config = self._config()
        tasks: list[str] | None = None
        job = filters.job
        desk = filters.desk
        if job is not None and job.endswith(DESK_JOB_SUFFIX):
            job_desk = job.removesuffix(DESK_JOB_SUFFIX)
            if job_desk not in {k.value for k in DeskKey} or (desk and desk != job_desk):
                return AIRunPage(items=[], next_cursor=None)
            desk = job_desk
        elif job is not None:
            tasks = tasks_of_job(job, config)
            if not tasks:
                return AIRunPage(items=[], next_cursor=None)
        after = _decode(cursor) if cursor else None
        derived = filters.derived
        batch = SCAN_BATCH if derived else size + 1
        items: list[AIRunSummaryRead] = []
        last_key: tuple[datetime, uuid.UUID] | None = None
        more = False
        for _ in range(SCAN_BATCHES if derived else 1):
            runs = await self._repo.page(
                tasks=tasks,
                status=filters.status.value if filters.status else None,
                subject=filters.subject,
                after=after,
                limit=batch,
            )
            views = await self._views(runs, config) if runs else []
            filled = False
            for index, (run, view) in enumerate(zip(runs, views, strict=True)):
                last_key = (run.created_at, run.id)
                if _matches(view, filters, desk, job):
                    items.append(view)
                if len(items) == size:
                    more = index < len(runs) - 1 or len(runs) == batch
                    filled = True
                    break
            if filled:
                break
            more = len(runs) == batch
            if not more:
                break
            after = last_key
        if not more or last_key is None:
            return AIRunPage(items=items, next_cursor=None)
        return AIRunPage(items=items, next_cursor=encode_cursor(last_key))

    async def get_run(self, run_id: uuid.UUID) -> AIRunDetailRead:
        run = await self._repo.get(run_id)
        if run is None:
            raise NotFoundError(copy.AI_RUN_ERRORS["not_found"])
        config = self._config()
        (view,) = await self._views([run], config)
        calls = await self._repo.calls(run.id, run.created_at)
        documents = await self._repo.documents(run.id, run.created_at)
        audit = (await self._repo.audit_counts([run.id], run.created_at)).get(run.id, 0)
        return AIRunDetailRead(
            **view.model_dump(),
            calls=[self._call(c) for c in calls],
            links=AIRunLinks(
                documents=documents,
                audit_count=audit,
                approval_id=view.approval_id,
                desk_case_id=view.desk_case_id,
            ),
        )

    # ---- building

    async def _views(self, runs: Sequence[AIRun], config: RouterConfig) -> list[AIRunSummaryRead]:
        ids = [r.id for r in runs]
        since = min(r.created_at for r in runs)
        subjects = [subject_ref_of(r.input_refs, r.shipment_id) for r in runs]
        by_type: dict[str, set[uuid.UUID]] = defaultdict(set)
        for found in subjects:
            if found is not None:
                by_type[found[0]].add(found[1])
        refs: dict[tuple[str, uuid.UUID], str] = {}
        for record_type, record_ids in by_type.items():
            for rid, ref in (await self._repo.record_refs(record_type, sorted(record_ids))).items():
                refs[(record_type, rid)] = ref
        linked = _Linked(
            approvals=await self._repo.approvals(ids, since),
            turns=await self._repo.desk_turns(ids, since),
            audits=await self._repo.audit_counts(ids, since),
            shadows=await self._repo.shadow_linked(ids, since),
            refs=refs,
        )
        return [
            self._view(run, subject, linked, config)
            for run, subject in zip(runs, subjects, strict=True)
        ]

    def _view(
        self,
        run: AIRun,
        subject: tuple[str, uuid.UUID] | None,
        linked: _Linked,
        config: RouterConfig,
    ) -> AIRunSummaryRead:
        approval = linked.approvals.get(run.id)
        turn = linked.turns.get(run.id)
        desk = turn.desk if turn else None
        shadow = run.input_refs.get("mode") == "shadow" or run.id in linked.shadows
        job = job_of(run.task, desk, config)
        ref = linked.refs.get(subject) if subject else None
        label = (
            copy.AI_RUN_DESK_SUMMARY
            if desk
            else copy.AI_RUN_TASK_SUMMARIES.get(run.task, copy.AI_RUN_FALLBACK_SUMMARY)
        )
        case_id = turn.case_id if turn else (approval.desk_case_id if approval else None)
        return AIRunSummaryRead(
            id=run.id,
            created_at=run.created_at,
            finished_at=run.finished_at,
            job=job,
            job_label=job_label(job),
            desk=desk,
            summary=f"{label} · {ref}" if ref else label,
            task=run.task,
            tier=run.tier,
            status=run.status,
            outcome=outcome_of(
                approval_status=approval.status if approval else None,
                wrote_data=linked.audits.get(run.id, 0) > 0,
                shadow=shadow,
                status=run.status,
            ),
            mode="shadow" if shadow else "on",
            model=run.model,
            provider=run.provider,
            prompt_id=run.prompt_id,
            prompt_version=run.prompt_version,
            attempts=run.attempts,
            subject=AIRunSubject(type=subject[0], id=subject[1], ref=ref) if subject else None,
            approval_id=approval.id if approval else None,
            desk_case_id=case_id,
            input_tokens=run.input_tokens,
            cached_input_tokens=run.cached_input_tokens,
            output_tokens=run.output_tokens,
            cost_usd=money_str(run.cost_usd, visible=self._costs),
            latency_ms=run.latency_ms,
            reason=run.reason,
            error=short_error(run.error),
        )

    def _call(self, call: LLMCall) -> LLMCallSummaryRead:
        return LLMCallSummaryRead(
            id=call.id,
            created_at=call.created_at,
            attempt=call.attempt,
            purpose=call.purpose,
            status=call.status,
            model=call.model,
            provider=call.provider,
            input_tokens=call.input_tokens,
            output_tokens=call.output_tokens,
            cost_usd=money_str(call.cost_usd, visible=self._costs),
            latency_ms=call.latency_ms,
        )


def _matches(view: AIRunSummaryRead, f: AIRunFilters, desk: str | None, job: str | None) -> bool:
    return (
        (f.outcome is None or view.outcome == f.outcome)
        and (f.mode is None or view.mode == f.mode)
        and (desk is None or view.desk == desk)
        and (job is None or view.job == job)
    )


def _decode(cursor: str) -> tuple[datetime, uuid.UUID]:
    created_at, run_id = decode_cursor(cursor, arity=2)
    if not isinstance(created_at, datetime) or not isinstance(run_id, uuid.UUID):
        raise BadRequestError("This page link is no longer valid. Reload the list.")
    return created_at, run_id
