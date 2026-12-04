"""Desk cases for people (screens AI-10 "Next steps", AI-11 "Desk case"; ADR 0211).

Reading a case needs the read permission of its record's kind; pausing, resuming and waking it
need the write permission (a person who can't change the shipment can't steer the AI on it).
Pausing stops every turn at once (pending wakes are cancelled); resuming asks for a turn.
Waking asks for a turn now and needs the desk's AI switch on (409 `ai_feature_disabled`
otherwise); everything else works with AI off, so cases opened earlier stay readable.
"""

from __future__ import annotations

import builtins
import uuid
from datetime import datetime
from decimal import Decimal
from typing import Any, NoReturn

from pydantic import JsonValue

from app.ai.desks.registry import DeskRegistry, desks
from app.core import clock, copy
from app.core.ai_features import disabled_error
from app.core.constants import AuditAction
from app.core.desk_constants import (
    DESK_CASE_SUBJECT,
    MAX_TURNS_PER_DAY,
    CandidateKind,
    CandidateOutcome,
    DeskCaseStatus,
    DeskKey,
    DeskLinkRole,
    Provenance,
    SelectionSource,
    TurnStatus,
    TurnTrigger,
)
from app.core.exceptions import ConflictError, NotFoundError, PermissionDeniedError
from app.core.http import ensure_version
from app.core.subjects import SubjectType, readable_types, spec_for
from app.core.tenancy import TenantContext
from app.models.desk import DeskCase, DeskCaseLink, DeskTurn
from app.repositories.desk import DeskRepositories
from app.repositories.records import MemberDirectory
from app.repositories.subjects import KINDS, SubjectRepository, SubjectRow
from app.schemas.auth import CurrentUser
from app.schemas.desk import (
    CandidateRead,
    DeskCaseLinkRead,
    DeskCasePage,
    DeskCasePause,
    DeskCaseRead,
    DeskTurnPage,
    DeskTurnRead,
    DeskWakeRead,
    OpenItemRead,
    SelectedRead,
    SelectionRead,
    TurnResultRead,
)
from app.services.ai_feature_service import AIFeatureService
from app.services.ai_gateway import AIActor
from app.services.desk_case_view import done_at_of, newest_by_item, plan_item_read, turn_selections

_BASE_CANDIDATE_FIELDS = {"id", "item_key", "kind", "label", "priority", "trigger_provenance"}


def _month_start() -> datetime:
    now = clock.now()
    return now.replace(day=1, hour=0, minute=0, second=0, microsecond=0)


def item_read(raw: dict[str, Any]) -> OpenItemRead:
    provenance = Provenance(raw.get("provenance", Provenance.DETERMINISTIC.value))
    return OpenItemRead(
        key=str(raw["key"]),
        title=str(raw["title"]),
        deadline=raw.get("deadline"),
        depends_on=[str(d) for d in raw.get("depends_on", [])],
        priority=int(raw.get("priority", 100)),
        waiting_on=raw.get("waiting_on"),
        provenance=provenance,
        provenance_label=copy.DESK_PROVENANCE_LABELS[provenance.value],
    )


def turn_read(turn: DeskTurn) -> DeskTurnRead:
    status = TurnStatus(turn.status)
    reason = turn.status_reason
    selection = None
    if turn.selection is not None:
        source = SelectionSource(turn.selection_source)
        note = turn.selection.get("note")
        selection = SelectionRead(
            source=source,
            selected=[SelectedRead(**s) for s in turn.selection.get("selected", [])],
            note=note,
            note_label=copy.LABELS["suggested_by_ai"]
            if note and source is SelectionSource.MODEL
            else None,
        )
    return DeskTurnRead(
        id=turn.id,
        case_id=turn.case_id,
        seq=turn.seq,
        trigger=TurnTrigger(turn.trigger),
        trigger_label=copy.DESK_TRIGGER_LABELS[turn.trigger],
        status=status,
        status_label=copy.DESK_TURN_STATUS_LABELS[status.value],
        status_reason=reason,
        reason_label=_reason_label(reason),
        snapshot_hash=turn.snapshot_hash,
        record_versions=list(turn.record_versions),
        items=[item_read(i) for i in turn.items],
        candidates=[
            CandidateRead(
                id=c["id"],
                item_key=c["item_key"],
                kind=CandidateKind(c["kind"]),
                label=c["label"],
                priority=int(c["priority"]),
                trigger_provenance=Provenance(c["trigger_provenance"]),
                data={k: v for k, v in c.items() if k not in _BASE_CANDIDATE_FIELDS},
            )
            for c in turn.candidates
        ],
        selection=selection,
        results=[
            TurnResultRead(
                candidate_id=r.get("candidate_id"),
                item_key=str(r["item_key"]),
                kind=CandidateKind(r["kind"]) if r.get("kind") else None,
                outcome=CandidateOutcome(r["outcome"]),
                outcome_label=copy.DESK_OUTCOME_LABELS[r["outcome"]],
                detail=r.get("detail"),
                ref=uuid.UUID(r["ref"]) if r.get("ref") else None,
            )
            for r in turn.results
        ],
        ai_run_id=turn.ai_run_id,
        cost_usd=turn.cost_usd,
        started_at=turn.started_at,
        finished_at=turn.finished_at,
        desk=DeskKey(turn.desk),
        items_count=len(turn.items),
        used_model=turn.selection_source == SelectionSource.MODEL.value,
        selections=turn_selections(turn),
    )


def _reason_label(reason: str | None) -> str | None:
    if reason is None:
        return None
    label = copy.DESK_REASONS.get(reason)
    return label.format(limit=MAX_TURNS_PER_DAY) if label else None


class DeskCaseService:
    def __init__(
        self,
        ctx: TenantContext,
        repos: DeskRepositories,
        features: AIFeatureService,
        *,
        registry: DeskRegistry = desks,
    ) -> None:
        self._ctx = ctx
        self._r = repos
        self._features = features
        self._registry = registry

    # ---------------------------------------------------------------- reads

    async def list(
        self,
        current: CurrentUser,
        *,
        desk: DeskKey | None,
        subject_type: SubjectType | None,
        subject_id: uuid.UUID | None,
        status: DeskCaseStatus | None,
        cursor: str | None,
        limit: int | None,
    ) -> DeskCasePage:
        readable = {t.value for t in readable_types(current.permissions)}
        if subject_type is not None and subject_type.value not in readable:
            self._deny(subject_type)
        rows, next_cursor = await self._r.cases.search(
            subject_types=readable,
            desk=desk.value if desk else None,
            subject_type=subject_type.value if subject_type else None,
            subject_id=subject_id,
            status=status.value if status else None,
            cursor=cursor,
            limit=limit,
        )
        return DeskCasePage(items=await self._read_many(rows, current), next_cursor=next_cursor)

    async def get(self, case_id: uuid.UUID, current: CurrentUser) -> DeskCaseRead:
        case = await self._case(case_id, current)
        return (await self._read_many([case], current))[0]

    async def turns(
        self,
        case_id: uuid.UUID,
        current: CurrentUser,
        *,
        cursor: str | None,
        limit: int | None,
    ) -> DeskTurnPage:
        case = await self._case(case_id, current)
        rows, next_cursor = await self._r.turns.page_for_case(case.id, cursor=cursor, limit=limit)
        return DeskTurnPage(items=[turn_read(t) for t in rows], next_cursor=next_cursor)

    # ---------------------------------------------------------------- a person steers the AI

    async def pause(
        self,
        case_id: uuid.UUID,
        current: CurrentUser,
        body: DeskCasePause,
        *,
        expected_version: int | None,
    ) -> DeskCaseRead:
        case = await self._case(case_id, current, write=True, lock=True)
        if expected_version is not None:
            ensure_version(expected_version, case.version)
        if case.status == DeskCaseStatus.CLOSED.value:
            raise ConflictError(copy.DESK_ERRORS["closed"], details={"code": "desk_case_closed"})
        if case.status == DeskCaseStatus.PAUSED.value:
            raise ConflictError(
                copy.DESK_ERRORS["already_paused"], details={"code": "desk_case_paused"}
            )
        before = case.status
        case.status = DeskCaseStatus.PAUSED.value
        case.paused_at = clock.now()
        case.paused_by = current.user_id
        case.pause_reason = body.reason or None
        case.next_wake_at = None
        case.version += 1
        await self._r.wakes.cancel(case.id)
        await self._r.cases.flush()
        await self._r.cases.refresh(case)
        await self._record(case, "paused", before, {"reason": body.reason})
        return (await self._read_many([case], current))[0]

    async def resume(
        self, case_id: uuid.UUID, current: CurrentUser, *, expected_version: int | None
    ) -> DeskCaseRead:
        case = await self._case(case_id, current, write=True, lock=True)
        if expected_version is not None:
            ensure_version(expected_version, case.version)
        if case.status != DeskCaseStatus.PAUSED.value:
            raise ConflictError(
                copy.DESK_ERRORS["not_paused"], details={"code": "desk_case_not_paused"}
            )
        before = case.status
        case.status = DeskCaseStatus.ACTIVE.value
        case.paused_at = None
        case.paused_by = None
        case.pause_reason = None
        case.version += 1
        # Look again now: things may have changed while it was paused.
        case.next_wake_at = await self._r.wakes.request(
            tenant_id=self._ctx.tenant_id,
            case_id=case.id,
            at=clock.now(),
            payload={"trigger": TurnTrigger.PERSON.value, "by": str(current.user_id)},
        )
        await self._r.cases.flush()
        await self._r.cases.refresh(case)
        await self._record(case, "resumed", before, {})
        return (await self._read_many([case], current))[0]

    async def wake(self, case_id: uuid.UUID, current: CurrentUser) -> DeskWakeRead:
        case = await self._case(case_id, current, write=True, lock=True)
        desk = self._registry.get(case.desk)
        if desk is None:
            raise ConflictError(
                copy.DESK_ERRORS["desk_unavailable"], details={"code": "desk_unavailable"}
            )
        decision = await self._features.decision(desk.feature)
        if not decision.enabled:
            raise disabled_error(decision)
        if case.status != DeskCaseStatus.ACTIVE.value:
            code = "desk_case_paused" if case.status == "paused" else "desk_case_closed"
            key = "already_paused" if case.status == "paused" else "closed"
            raise ConflictError(copy.DESK_ERRORS[key], details={"code": code})
        wake_at = await self._r.wakes.request(
            tenant_id=self._ctx.tenant_id,
            case_id=case.id,
            at=clock.now(),
            payload={"trigger": TurnTrigger.PERSON.value, "by": str(current.user_id)},
        )
        case.next_wake_at = wake_at
        await self._r.cases.flush()
        await self._r.cases.refresh(case)
        await self._record(case, "woken", case.status, {})
        return DeskWakeRead(case_id=case.id, wake_at=wake_at)

    # ---------------------------------------------------------------- helpers

    def _deny(self, subject_type: SubjectType | str, *, write: bool = False) -> NoReturn:
        raise PermissionDeniedError(
            copy.RECORDS["no_access"],
            context={"subject_type": str(subject_type), "write": write},
        )

    async def _case(
        self,
        case_id: uuid.UUID,
        current: CurrentUser,
        *,
        write: bool = False,
        lock: bool = False,
    ) -> DeskCase:
        case = await (self._r.cases.get_locked(case_id) if lock else self._r.cases.get(case_id))
        if case is None:
            raise NotFoundError(copy.DESK_ERRORS["not_found"])
        try:
            spec = spec_for(SubjectType(case.subject_type))
        except ValueError:
            self._deny(case.subject_type, write=write)
        if (spec.write if write else spec.read) not in current.permissions:
            self._deny(case.subject_type, write=write)
        return case

    async def _record(
        self, case: DeskCase, what: str, before: str, changes: dict[str, JsonValue]
    ) -> None:
        line = copy.DESK_ACTIVITY[what].format(desk=copy.DESK_NAMES[case.desk])
        diff: dict[str, Any] = {k: {"to": v} for k, v in changes.items() if v is not None}
        if before != case.status:
            diff["status"] = {"from": before, "to": case.status}
        await self._r.audit.record(
            self._ctx,
            action=AuditAction.UPDATE.value,
            subject_type=DESK_CASE_SUBJECT,
            subject_id=case.id,
            summary=line,
            changes=diff,
        )
        await self._r.events.append(
            self._ctx,
            type=f"desk_case.{what}",
            subject_type=DESK_CASE_SUBJECT,
            subject_id=case.id,
            payload={
                "desk": case.desk,
                "subject_type": case.subject_type,
                "subject_id": str(case.subject_id),
                "status": case.status,
                "line": line,
            },
        )

    async def _read_many(
        self, rows: builtins.list[DeskCase], current: CurrentUser
    ) -> builtins.list[DeskCaseRead]:
        """Read a page of cases. Every lookup is one batched query per page, never per case."""
        if not rows:
            return []
        now = clock.now()
        ids = [r.id for r in rows]
        links = await self._r.links.for_cases(ids)
        spent = await self._r.turns.costs_since(ids, _month_start())
        today = await self._r.turns.ran_since_many(
            ids, now.replace(hour=0, minute=0, second=0, microsecond=0)
        )
        latest = await self._r.turns.newest_completed(ids)
        approvals = await self._r.turns.approvals_for_cases(ids)
        tasks = await self._r.turns.tasks_for_cases(ids)
        # Records: only kinds the caller may read (others leak nothing, not even a reference).
        readable = set(readable_types(current.permissions))
        pairs: set[tuple[SubjectType, uuid.UUID]] = set()
        for case in rows:
            for subject_type, subject_id in [
                (case.subject_type, case.subject_id),
                *((link.subject_type, link.subject_id) for link in links.get(case.id, [])),
            ]:
                kind = _known_kind(subject_type)
                if kind is not None and kind in readable:
                    pairs.add((kind, subject_id))
        subjects = await self._r.repo(SubjectRepository).describe(pairs)
        # Names: active members of this workspace only (memberships are RLS-scoped).
        people = {c.paused_by for c in rows if c.paused_by is not None}
        people |= {
            a.decided_by for found in approvals.values() for a in found if a.decided_by is not None
        }
        members = await self._r.repo(MemberDirectory).by_ids(sorted(people))
        names = {uid: m.full_name for uid, m in members.items()}
        enabled: dict[str, bool] = {}
        out: builtins.list[DeskCaseRead] = []
        for case in rows:
            desk = self._registry.get(case.desk)
            if desk is None:
                on = False
            else:
                if desk.feature.value not in enabled:
                    enabled[desk.feature.value] = await self._features.enabled(desk.feature)
                on = enabled[desk.feature.value]
            status = DeskCaseStatus(case.status)
            last = TurnStatus(case.last_turn_status) if case.last_turn_status else None
            subject = _subject(subjects, case.subject_type, case.subject_id)
            by_approval = newest_by_item(approvals.get(case.id, []), case.id)
            by_task = newest_by_item(tasks.get(case.id, []), case.id)
            open_keys = {str(i["key"]) for i in case.open_items}
            turn = latest.get(case.id)
            out.append(
                DeskCaseRead(
                    id=case.id,
                    desk=DeskKey(case.desk),
                    desk_name=copy.DESK_NAMES[case.desk],
                    subject_type=case.subject_type,
                    subject_id=case.subject_id,
                    subject_ref=subject.ref if subject else None,
                    subject_label=subject.title if subject else None,
                    status=status,
                    status_label=copy.DESK_CASE_STATUS_LABELS[status.value],
                    ai_enabled=on,
                    open_items=[
                        plan_item_read(
                            item_read(raw),
                            approval=by_approval.get(str(raw["key"])),
                            task=by_task.get(str(raw["key"])),
                            names=names,
                            turn=turn,
                            open_keys=open_keys,
                            now=now,
                        )
                        for raw in case.open_items
                    ],
                    done_items=[
                        plan_item_read(
                            item_read(raw),
                            approval=by_approval.get(str(raw["key"])),
                            task=by_task.get(str(raw["key"])),
                            names=names,
                            done_at=done_at,
                        )
                        for raw in case.done_items
                        if (done_at := done_at_of(raw)) is not None
                    ],
                    links=[
                        _link_read(link, _subject(subjects, link.subject_type, link.subject_id))
                        for link in links.get(case.id, [])
                    ],
                    next_wake_at=case.next_wake_at,
                    last_turn_id=case.last_turn_id,
                    last_turn_at=case.last_turn_at,
                    last_turn_status=last,
                    last_turn_status_label=copy.DESK_TURN_STATUS_LABELS[last.value]
                    if last
                    else None,
                    turn_count=case.turn_count,
                    turns_today=today.get(case.id, 0),
                    turns_per_day=MAX_TURNS_PER_DAY,
                    budget_usd_month=case.budget_usd_month,
                    spent_usd_month=spent.get(case.id, Decimal(0)),
                    paused_at=case.paused_at,
                    paused_by=case.paused_by,
                    paused_by_name=names.get(case.paused_by) if case.paused_by else None,
                    pause_reason=case.pause_reason,
                    closed_at=case.closed_at,
                    created_at=case.created_at,
                    updated_at=case.updated_at,
                    version=case.version,
                )
            )
        return out


def _known_kind(subject_type: str) -> SubjectType | None:
    """A link's kind when the subject registry knows it (`desk_case_links.subject_type` is free
    text)."""
    try:
        kind = SubjectType(subject_type)
    except ValueError:
        return None
    return kind if kind in KINDS else None


def _subject(
    subjects: dict[tuple[SubjectType, uuid.UUID], SubjectRow],
    subject_type: str,
    subject_id: uuid.UUID,
) -> SubjectRow | None:
    kind = _known_kind(subject_type)
    return subjects.get((kind, subject_id)) if kind is not None else None


def _link_read(link: DeskCaseLink, subject: SubjectRow | None) -> DeskCaseLinkRead:
    return DeskCaseLinkRead(
        subject_type=link.subject_type,
        subject_id=link.subject_id,
        role=DeskLinkRole(link.role),
        ref=subject.ref if subject else None,
        label=subject.title if subject else None,
    )


def actor_label(desk: DeskKey) -> str:
    """How AI writes by this desk are labelled in history (`ai:<desk>_desk`)."""
    return AIActor(desk=desk).label
