"""Choosing among candidates (ADR 0210 §4.2 step 4, ADR 0211).

Deterministic first: when no item has more than one candidate, every item's candidate is taken
in default order and no model is called. Otherwise the desk's selector task chooses, and its
answer is checked here before anything runs: an id that wasn't offered, two candidates for one
item or a deferral past an item's deadline make the whole selection unusable (`needs_review`,
nothing executed).

The selector call runs with no database transaction open (the runtime closes its read before
calling `select`).
"""

from __future__ import annotations

import uuid
from collections.abc import Sequence
from dataclasses import dataclass
from datetime import datetime
from decimal import Decimal
from typing import Literal, Protocol

from app.ai.desks.base import CaseRef, Desk
from app.ai.desks.candidates import CandidateType, OpenItem
from app.ai.desks.snapshot import Snapshot, canonical_json
from app.ai.router.router import ModelRouter, RunContext
from app.ai.schemas.desk_selection import DeskSelection, SelectedCandidate
from app.clients.llm.base import LLMMessage
from app.core.constants import AIRunStatus
from app.core.desk_constants import SelectionReason
from app.core.exceptions import AIFeatureDisabledError
from app.core.logging import get_logger
from app.core.tenancy import TenantContext

log = get_logger("desks.selection")

SelectionStatus = Literal["ok", "needs_review", "deferred", "disabled"]


class SelectionError(ValueError):
    """The selector's answer can't be used as it is."""

    def __init__(self, code: str, message: str) -> None:
        super().__init__(message)
        self.code = code


@dataclass(frozen=True, slots=True)
class Choice:
    candidate: CandidateType
    defer_until: datetime | None
    reason: SelectionReason


def ordered_items(items: Sequence[OpenItem]) -> list[OpenItem]:
    """Default order: priority, then deadline (soonest first), then the desk's own order."""
    return [
        item
        for _, item in sorted(
            enumerate(items),
            key=lambda pair: (
                pair[1].priority,
                pair[1].deadline.timestamp() if pair[1].deadline else float("inf"),
                pair[0],
            ),
        )
    ]


def by_item(candidates: Sequence[CandidateType]) -> dict[str, list[CandidateType]]:
    out: dict[str, list[CandidateType]] = {}
    for c in candidates:
        out.setdefault(c.item_key, []).append(c)
    for group in out.values():
        group.sort(key=lambda c: (c.priority, c.id))
    return out


def needs_model(candidates: Sequence[CandidateType]) -> bool:
    """A model is asked only when some item has a real choice."""
    return any(len(group) > 1 for group in by_item(candidates).values())


def default_selection(
    items: Sequence[OpenItem], candidates: Sequence[CandidateType]
) -> DeskSelection:
    """Every item's first candidate (by priority), items in default order. No model."""
    groups = by_item(candidates)
    selected = [
        SelectedCandidate(
            candidate_id=groups[i.key][0].id, reason_code=SelectionReason.DEFAULT_ORDER
        )
        for i in ordered_items(items)
        if groups.get(i.key)
    ]
    return DeskSelection(selected=selected)


def check_selection(
    selection: DeskSelection,
    items: Sequence[OpenItem],
    candidates: Sequence[CandidateType],
    *,
    now: datetime,
) -> list[Choice]:
    """The chosen candidates in execution order, or `SelectionError` (nothing runs)."""
    offered = {c.id: c for c in candidates}
    item_by_key = {i.key: i for i in items}
    seen_ids: set[str] = set()
    seen_items: set[str] = set()
    picked: dict[str, Choice] = {}
    for s in selection.selected:
        candidate = offered.get(s.candidate_id)
        if candidate is None:
            raise SelectionError("unknown_candidate", "the selector chose an id it wasn't offered")
        if s.candidate_id in seen_ids:
            raise SelectionError("duplicate_choice", "the selector chose a candidate twice")
        if candidate.item_key in seen_items:
            raise SelectionError(
                "two_for_one_item", "the selector chose two candidates for one item"
            )
        seen_ids.add(s.candidate_id)
        seen_items.add(candidate.item_key)
        defer = s.defer_until if s.defer_until is not None and s.defer_until > now else None
        deadline = item_by_key[candidate.item_key].deadline
        if defer is not None and deadline is not None and defer > deadline:
            raise SelectionError(
                "deferred_past_deadline", "the selector deferred an item past its deadline"
            )
        picked[candidate.item_key] = Choice(candidate, defer, s.reason_code)
    return [picked[i.key] for i in ordered_items(items) if i.key in picked]


# ---------------------------------------------------------------- the selector port


@dataclass(frozen=True, slots=True)
class SelectionRequest:
    desk: Desk
    case: CaseRef
    turn_id: uuid.UUID
    snapshot: Snapshot
    items: Sequence[OpenItem]
    candidates: Sequence[CandidateType]
    now: datetime


@dataclass(frozen=True, slots=True)
class SelectionResult:
    status: SelectionStatus
    selection: DeskSelection | None = None
    ai_run_id: uuid.UUID | None = None
    cost_usd: Decimal = Decimal(0)
    reason: str | None = None
    retry_after_s: float | None = None
    model: str | None = None


class DeskSelector(Protocol):
    def ceiling_usd(self, desk: Desk) -> Decimal | None:
        """The most one selector call may cost (None: no selector task is configured)."""
        ...

    async def select(self, ctx: TenantContext, request: SelectionRequest) -> SelectionResult: ...


def selector_input(request: SelectionRequest) -> str:
    """What the selector reads: the snapshot's typed facts, the items and the candidates (ids,
    labels and kinds only). All of it is our own data; no outside text reaches a desk."""
    items = [
        {
            "key": i.key,
            "title": i.title,
            "deadline": i.deadline.isoformat() if i.deadline else None,
            "depends_on": list(i.depends_on),
            "priority": i.priority,
            "waiting_on": i.waiting_on,
        }
        for i in ordered_items(request.items)
    ]
    candidates = [
        {
            "id": c.id,
            "item": c.item_key,
            "kind": c.kind,
            "does": c.label,
            "priority": c.priority,
        }
        for c in request.candidates
    ]
    return canonical_json(
        {
            "now": request.now.isoformat(),
            "snapshot": request.snapshot.canonical(),
            "open_items": items,
            "candidates": candidates,
        }
    )


class ModelDeskSelector:
    """The desk's selector task through `ModelRouter` (structured, `desk_selection.v1`)."""

    def __init__(self, router: ModelRouter) -> None:
        self._router = router

    def ceiling_usd(self, desk: Desk) -> Decimal | None:
        try:
            return self._router.config.task(desk.selector_task).cost_ceiling_usd
        except KeyError:
            return None

    async def select(self, ctx: TenantContext, request: SelectionRequest) -> SelectionResult:
        meta = RunContext(
            workflow="desk",
            node=request.desk.key.value,
            input_refs={
                "desk_case_id": str(request.case.id),
                "desk_turn_id": str(request.turn_id),
                "snapshot_hash": request.snapshot.hash(),
            },
            shipment_id=request.case.subject_id
            if request.case.subject_type == "shipment"
            else None,
        )
        try:
            result = await self._router.run(
                ctx,
                request.desk.selector_task,
                messages=[LLMMessage.user(selector_input(request))],
                output_type=DeskSelection,
                meta=meta,
                prompt_vars={"desk_name": request.desk.name},
            )
        except AIFeatureDisabledError:
            return SelectionResult(status="disabled", reason="ai_feature_disabled")
        run_id = result.run.id
        if result.status is AIRunStatus.DEFERRED:
            return SelectionResult(
                status="deferred",
                ai_run_id=run_id,
                cost_usd=result.cost_usd,
                reason=result.reason,
                retry_after_s=result.retry_after_s,
            )
        if not result.ok or result.output is None:
            return SelectionResult(
                status="needs_review",
                ai_run_id=run_id,
                cost_usd=result.cost_usd,
                reason=result.reason or "no_valid_output",
                model=result.model,
            )
        return SelectionResult(
            status="ok",
            selection=result.output,
            ai_run_id=run_id,
            cost_usd=result.cost_usd,
            model=result.model,
        )
