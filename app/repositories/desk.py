"""Desk cases, links, turns and their wake timers (ADR 0211). Tenant-scoped (RLS)."""

from __future__ import annotations

import builtins
import uuid
from collections.abc import Awaitable, Callable, Collection, Sequence
from dataclasses import dataclass
from datetime import datetime
from decimal import Decimal
from typing import Any

from sqlalchemy import String, and_, any_, case, cast, func, literal, select, update
from sqlalchemy.dialects.postgresql import JSONB, array, distinct_on, insert
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy.orm import load_only

from app.core.approval_constants import ApprovalRoute, ApprovalStatus
from app.core.constants import TimerStatus
from app.core.desk_constants import (
    DESK_CASE_SUBJECT,
    DESK_WAKE_TIMER,
    DeskCaseStatus,
    DeskLinkRole,
    TurnStatus,
)
from app.core.shipment_constants import OPEN_TASK_STATUSES
from app.core.subjects import SubjectType
from app.db.after_commit import after_commit
from app.db.entities import EntityScopedMixin
from app.models.approval import Approval
from app.models.desk import DeskCase, DeskCaseLink, DeskTurn
from app.models.outbox import Timer
from app.models.task import Task
from app.repositories.activity import AuditRepository, EventRepository
from app.repositories.ai_feature import AIFeatureSettingRepository
from app.repositories.base import BaseRepository
from app.repositories.subjects import KINDS


@dataclass(frozen=True)
class DeskCounts:
    """One desk's cases by bucket and its spend (`GET /desks`), from one grouped query."""

    desk: str
    open_cases: int
    paused_cases: int
    waiting_for_you: int
    scheduled: int
    done_7d: int
    cases_over_budget: int
    spent_usd_month: Decimal
    last_turn_at: datetime | None

    @property
    def in_progress(self) -> int:
        return self.open_cases - self.waiting_for_you - self.scheduled


class DeskCaseRepository(BaseRepository[DeskCase]):
    model = DeskCase

    async def get_locked(self, case_id: uuid.UUID) -> DeskCase | None:
        stmt = (
            select(DeskCase)
            .where(DeskCase.id == case_id)
            .with_for_update()
            .execution_options(populate_existing=True)
        )
        return (await self.db.execute(stmt)).scalar_one_or_none()

    async def for_record(
        self, desk: str, subject_type: str, subject_id: uuid.UUID
    ) -> DeskCase | None:
        # Across entities: callers already checked the record (next steps) or must find the
        # case whatever the writer's entity scope (opening, ADR 0130). Safe only while desks open
        # cases on entity-scoped kinds (a desk on e.g. `party` must revisit this, #602 note).
        stmt = (
            select(DeskCase)
            .where(
                DeskCase.desk == desk,
                DeskCase.subject_type == subject_type,
                DeskCase.subject_id == subject_id,
            )
            .execution_options(entity_scope=False)
        )
        return (await self.db.execute(stmt)).scalar_one_or_none()

    async def entity_of(self, subject_type: str, subject_id: uuid.UUID) -> uuid.UUID | None:
        """The legal entity of the record a case is opened on, whatever the writer's entity
        scope; None for a kind without entities or a missing record (the database then fills the
        caller's chosen entity, else the workspace default)."""
        try:
            kind = KINDS[SubjectType(subject_type)]
        except (ValueError, KeyError):
            return None
        model = kind.model
        if not issubclass(model, EntityScopedMixin):
            return None
        stmt = (
            select(model.entity_id)
            .where(kind.id == subject_id)
            .execution_options(entity_scope=False)
        )
        found: uuid.UUID | None = (await self.db.execute(stmt)).scalar_one_or_none()
        return found

    async def open_once(self, row: DeskCase) -> tuple[DeskCase, bool]:
        """Create the case once per desk and record; concurrent openers find the same row.
        Returns the case and whether this call created it."""
        inserted = await self.db.execute(
            insert(DeskCase)
            .values(
                id=row.id,
                tenant_id=row.tenant_id,
                desk=row.desk,
                subject_type=row.subject_type,
                subject_id=row.subject_id,
                entity_id=row.entity_id,
                status=row.status,
                open_items=row.open_items,
                version=row.version,
                turn_count=0,
                budget_usd_month=row.budget_usd_month,
            )
            .on_conflict_do_nothing(
                index_elements=["tenant_id", "desk", "subject_type", "subject_id"]
            )
            .returning(DeskCase.id)
        )
        created = inserted.scalar_one_or_none() is not None
        found = await self.for_record(row.desk, row.subject_type, row.subject_id)
        assert found is not None
        return found, created

    async def linked_to(
        self, subject_type: str, subject_id: uuid.UUID, *, desks: Collection[str]
    ) -> builtins.list[DeskCase]:
        """Active cases of these desks that a record is linked to (its own case included)."""
        if not desks:
            return []
        stmt = (
            select(DeskCase)
            .join(DeskCaseLink, DeskCaseLink.case_id == DeskCase.id)
            .where(
                DeskCaseLink.subject_type == subject_type,
                DeskCaseLink.subject_id == subject_id,
                DeskCase.status == DeskCaseStatus.ACTIVE.value,
                DeskCase.desk.in_(list(desks)),
            )
            .order_by(DeskCase.id)
            # A change wakes every linked case, whatever the writer's entity scope (ADR 0130).
            .execution_options(entity_scope=False)
        )
        return list((await self.db.execute(stmt)).scalars().unique())

    async def search(
        self,
        *,
        subject_types: Collection[str],
        desk: str | None,
        subject_type: str | None,
        subject_id: uuid.UUID | None,
        status: str | None,
        cursor: str | None,
        limit: int | None,
    ) -> tuple[builtins.list[DeskCase], str | None]:
        stmt = select(DeskCase).where(DeskCase.subject_type.in_(list(subject_types)))
        if desk is not None:
            stmt = stmt.where(DeskCase.desk == desk)
        if subject_type is not None:
            stmt = stmt.where(DeskCase.subject_type == subject_type)
        if subject_id is not None:
            stmt = stmt.where(DeskCase.subject_id == subject_id)
        if status is not None:
            stmt = stmt.where(DeskCase.status == status)
        return await self.page(
            stmt,
            sort=[DeskCase.updated_at, DeskCase.id],
            cursor=cursor,
            limit=limit,
            descending=True,
        )

    def after_commit(self, callback: Callable[[], Awaitable[None]]) -> None:
        """Run once this transaction has committed (enqueue a turn only for a stored wake)."""
        after_commit(self.db, callback)

    # --- #67 desks overview and next steps

    async def overview(
        self,
        *,
        subject_types: Collection[str],
        now: datetime,
        month_start: datetime,
        week_ago: datetime,
    ) -> dict[str, DeskCounts]:
        """Per desk, over cases of these record kinds: counts by bucket, spend this month and the
        newest turn, in one grouped query whatever the number of cases."""
        spend = (
            select(DeskTurn.case_id.label("case_id"), func.sum(DeskTurn.cost_usd).label("spent"))
            .where(DeskTurn.created_at >= month_start)
            .group_by(DeskTurn.case_id)
            .subquery()
        )
        approval_ids = select(Approval.desk_case_id).where(
            Approval.desk_case_id.is_not(None),
            Approval.status == ApprovalStatus.PENDING.value,
            Approval.route == ApprovalRoute.REQUIRE_APPROVAL.value,
        )
        task_case_ids = select(func.split_part(Task.dedupe_key, ":", 2)).where(
            Task.dedupe_key.like("desk:%"),
            Task.status.in_([s.value for s in OPEN_TASK_STATUSES]),
        )
        waiting = DeskCase.id.in_(approval_ids) | cast(DeskCase.id, String).in_(task_case_ids)
        active = DeskCase.status == DeskCaseStatus.ACTIVE.value
        spent = func.coalesce(spend.c.spent, 0)

        def count_where(*conditions: Any) -> Any:
            return func.count(case((and_(*conditions), 1)))

        stmt = (
            select(
                DeskCase.desk,
                count_where(active),
                count_where(DeskCase.status == DeskCaseStatus.PAUSED.value),
                count_where(active, waiting),
                count_where(active, ~waiting, DeskCase.next_wake_at > now),
                count_where(
                    DeskCase.status == DeskCaseStatus.CLOSED.value, DeskCase.closed_at >= week_ago
                ),
                count_where(active, spent >= DeskCase.budget_usd_month),
                func.coalesce(func.sum(spent), 0),
                func.max(DeskCase.last_turn_at),
            )
            .select_from(DeskCase)
            .outerjoin(spend, spend.c.case_id == DeskCase.id)
            .where(DeskCase.subject_type.in_(list(subject_types)))
            .group_by(DeskCase.desk)
        )
        return {
            row[0]: DeskCounts(
                desk=row[0],
                open_cases=int(row[1]),
                paused_cases=int(row[2]),
                waiting_for_you=int(row[3]),
                scheduled=int(row[4]),
                done_7d=int(row[5]),
                cases_over_budget=int(row[6]),
                spent_usd_month=Decimal(row[7]),
                last_turn_at=row[8],
            )
            for row in (await self.db.execute(stmt)).all()
        }


class DeskCaseLinkRepository(BaseRepository[DeskCaseLink]):
    model = DeskCaseLink

    async def link(
        self,
        *,
        tenant_id: uuid.UUID,
        case_id: uuid.UUID,
        subject_type: str,
        subject_id: uuid.UUID,
        role: DeskLinkRole,
    ) -> bool:
        """Link a record to a case once. True when the link is new."""
        result = await self.db.execute(
            insert(DeskCaseLink)
            .values(
                tenant_id=tenant_id,
                case_id=case_id,
                subject_type=subject_type,
                subject_id=subject_id,
                role=role.value,
            )
            .on_conflict_do_nothing(index_elements=["case_id", "subject_type", "subject_id"])
            .returning(DeskCaseLink.id)
        )
        return result.scalar_one_or_none() is not None

    async def for_case(self, case_id: uuid.UUID) -> builtins.list[DeskCaseLink]:
        stmt = (
            select(DeskCaseLink)
            .where(DeskCaseLink.case_id == case_id)
            .order_by(DeskCaseLink.created_at, DeskCaseLink.id)
        )
        return list((await self.db.execute(stmt)).scalars())

    async def for_cases(
        self, case_ids: Sequence[uuid.UUID]
    ) -> dict[uuid.UUID, builtins.list[DeskCaseLink]]:
        """Links of many cases in one query (lists never run one query per row)."""
        out: dict[uuid.UUID, builtins.list[DeskCaseLink]] = {c: [] for c in case_ids}
        if not case_ids:
            return out
        stmt = (
            select(DeskCaseLink)
            .where(DeskCaseLink.case_id.in_(list(case_ids)))
            .order_by(DeskCaseLink.created_at, DeskCaseLink.id)
        )
        for link in (await self.db.execute(stmt)).scalars():
            out[link.case_id].append(link)
        return out


class DeskTurnRepository(BaseRepository[DeskTurn]):
    """Append-only: turns are inserted once and never updated (partitioned, ADR 0006)."""

    model = DeskTurn

    async def append(self, turn: DeskTurn) -> DeskTurn:
        return await self.add(turn)

    async def get(self, id: uuid.UUID) -> DeskTurn | None:
        # The primary key is (id, created_at) on a partitioned table: look up by id alone.
        stmt = select(DeskTurn).where(DeskTurn.id == id)
        return (await self.db.execute(stmt)).scalar_one_or_none()

    async def page_for_case(
        self, case_id: uuid.UUID, *, cursor: str | None, limit: int | None
    ) -> tuple[builtins.list[DeskTurn], str | None]:
        stmt = select(DeskTurn).where(DeskTurn.case_id == case_id)
        return await self.page(
            stmt,
            sort=[DeskTurn.created_at, DeskTurn.id],
            cursor=cursor,
            limit=limit,
            descending=True,
        )

    async def ran_since(self, case_id: uuid.UUID, since: datetime) -> int:
        """Turns that ran (anything but `skipped`) since `since` (the daily cap)."""
        stmt = select(func.count()).where(
            DeskTurn.case_id == case_id,
            DeskTurn.created_at >= since,
            DeskTurn.status != TurnStatus.SKIPPED.value,
        )
        return int((await self.db.execute(stmt)).scalar_one())

    async def skipped_since(self, case_id: uuid.UUID, since: datetime, reason: str) -> bool:
        stmt = (
            select(DeskTurn.id)
            .where(
                DeskTurn.case_id == case_id,
                DeskTurn.created_at >= since,
                DeskTurn.status == TurnStatus.SKIPPED.value,
                DeskTurn.status_reason == reason,
            )
            .limit(1)
        )
        return (await self.db.execute(stmt)).scalar_one_or_none() is not None

    async def cost_since(self, case_id: uuid.UUID, since: datetime) -> Decimal:
        """Selector spend of a case since `since` (the monthly budget)."""
        stmt = select(func.coalesce(func.sum(DeskTurn.cost_usd), 0)).where(
            DeskTurn.case_id == case_id, DeskTurn.created_at >= since
        )
        return Decimal((await self.db.execute(stmt)).scalar_one())

    async def costs_since(
        self, case_ids: Sequence[uuid.UUID], since: datetime
    ) -> dict[uuid.UUID, Decimal]:
        if not case_ids:
            return {}
        stmt = (
            select(DeskTurn.case_id, func.sum(DeskTurn.cost_usd))
            .where(DeskTurn.case_id.in_(list(case_ids)), DeskTurn.created_at >= since)
            .group_by(DeskTurn.case_id)
        )
        return {cid: Decimal(total) for cid, total in await self.db.execute(stmt)}

    # --- #411 desk case read fields (batched per page, ADR 0451)

    async def ran_since_many(
        self, case_ids: Sequence[uuid.UUID], since: datetime
    ) -> dict[uuid.UUID, int]:
        """`ran_since` for many cases in one query (the daily-cap rule)."""
        if not case_ids:
            return {}
        stmt = (
            select(DeskTurn.case_id, func.count())
            .where(
                DeskTurn.case_id.in_(list(case_ids)),
                DeskTurn.created_at >= since,
                DeskTurn.status != TurnStatus.SKIPPED.value,
            )
            .group_by(DeskTurn.case_id)
        )
        return {cid: int(n) for cid, n in await self.db.execute(stmt)}

    async def newest_completed(self, case_ids: Sequence[uuid.UUID]) -> dict[uuid.UUID, DeskTurn]:
        """Each case's newest `completed` turn, in one query."""
        if not case_ids:
            return {}
        stmt = (
            select(DeskTurn)
            .where(
                DeskTurn.case_id.in_(list(case_ids)),
                DeskTurn.status == TurnStatus.COMPLETED.value,
            )
            .ext(distinct_on(DeskTurn.case_id))
            .order_by(DeskTurn.case_id, DeskTurn.created_at.desc(), DeskTurn.id.desc())
        )
        return {t.case_id: t for t in (await self.db.execute(stmt)).scalars()}

    async def approvals_for_cases(
        self, case_ids: Sequence[uuid.UUID]
    ) -> dict[uuid.UUID, builtins.list[Approval]]:
        """Approvals the cases' turns proposed (any status), in one query. Only the columns a
        step's state reads are loaded (not the payload JSON); touching another one raises."""
        out: dict[uuid.UUID, builtins.list[Approval]] = {c: [] for c in case_ids}
        if not case_ids:
            return out
        stmt = (
            select(Approval)
            .options(
                load_only(
                    Approval.id,
                    Approval.desk_case_id,
                    Approval.dedupe_key,
                    Approval.status,
                    Approval.route,
                    Approval.decided_by,
                    Approval.created_at,
                    raiseload=True,
                )
            )
            .where(Approval.desk_case_id.in_(list(case_ids)), Approval.dedupe_key.is_not(None))
        )
        for row in (await self.db.execute(stmt)).scalars():
            if row.desk_case_id is not None:
                out[row.desk_case_id].append(row)
        return out

    async def tasks_for_cases(
        self, case_ids: Sequence[uuid.UUID]
    ) -> dict[uuid.UUID, builtins.list[Task]]:
        """Tasks the cases' turns created (dedupe key `desk:<case_id>:...`), in one query. Only
        the columns a step's state reads are loaded; touching another one raises."""
        out: dict[uuid.UUID, builtins.list[Task]] = {c: [] for c in case_ids}
        if not case_ids:
            return out
        prefixes = {f"desk:{c}:": c for c in case_ids}
        stmt = (
            select(Task)
            .options(
                load_only(Task.id, Task.dedupe_key, Task.status, Task.created_at, raiseload=True)
            )
            .where(Task.dedupe_key.like(any_(array([f"{p}%" for p in prefixes]))))
        )
        for row in (await self.db.execute(stmt)).scalars():
            key = row.dedupe_key or ""
            case_id = next((c for p, c in prefixes.items() if key.startswith(p)), None)
            if case_id is not None:
                out[case_id].append(row)
        return out

    # --- #67 desks overview and next steps

    async def page_for_desk(
        self,
        desk: str,
        subject_types: Collection[str],
        *,
        cursor: str | None,
        limit: int | None,
    ) -> tuple[builtins.list[DeskTurn], str | None]:
        """A desk's turns on cases of these record kinds, newest first."""
        stmt = (
            select(DeskTurn)
            .join(DeskCase, DeskCase.id == DeskTurn.case_id)
            .where(DeskTurn.desk == desk, DeskCase.subject_type.in_(list(subject_types)))
        )
        return await self.page(
            stmt,
            sort=[DeskTurn.created_at, DeskTurn.id],
            cursor=cursor,
            limit=limit,
            descending=True,
        )


class DeskWakeRepository:
    """The `desk.wake` timers of cases. A case has at most one pending wake in normal operation;
    asking for an earlier one moves it earlier, never later (events coalesce into one turn)."""

    def __init__(self, db: AsyncSession) -> None:
        self.db = db

    async def request(
        self,
        *,
        tenant_id: uuid.UUID,
        case_id: uuid.UUID,
        at: datetime,
        payload: dict[str, Any],
        replace: bool = False,
    ) -> datetime:
        """Wake the case no later than `at` (with `replace`, at exactly `at`: the daily cap
        pushes the next look to tomorrow); returns when its pending wake is now due. A wake moved
        earlier takes the new payload (what made it earlier is why the turn runs).

        The UPDATE locks the pending timer, so the dispatcher (which claims with SKIP LOCKED)
        can't fire it under us; if the dispatcher already holds it, the UPDATE waits, finds it
        fired and a new wake is inserted. Either way the change that asked is seen by a turn."""
        earlier = Timer.due_at > at
        new_payload = literal(payload, type_=JSONB)
        moved = await self.db.execute(
            update(Timer)
            .where(
                Timer.kind == DESK_WAKE_TIMER,
                Timer.subject_type == DESK_CASE_SUBJECT,
                Timer.subject_id == case_id,
                Timer.status == TimerStatus.PENDING.value,
            )
            .values(
                due_at=at if replace else func.least(Timer.due_at, at),
                payload=new_payload
                if replace
                else case((earlier, new_payload), else_=Timer.payload),
            )
            .returning(Timer.due_at)
            .execution_options(synchronize_session=False)
        )
        due = [d for (d,) in moved]
        if due:
            return min(due)
        self.db.add(
            Timer(
                tenant_id=tenant_id,
                kind=DESK_WAKE_TIMER,
                subject_type=DESK_CASE_SUBJECT,
                subject_id=case_id,
                due_at=at,
                payload=payload,
            )
        )
        await self.db.flush()
        return at

    async def cancel(self, case_id: uuid.UUID) -> int:
        stmt = (
            update(Timer)
            .where(
                Timer.kind == DESK_WAKE_TIMER,
                Timer.subject_type == DESK_CASE_SUBJECT,
                Timer.subject_id == case_id,
                Timer.status == TimerStatus.PENDING.value,
            )
            .values(status=TimerStatus.CANCELLED.value)
            .returning(Timer.id)
            .execution_options(synchronize_session=False)
        )
        return len((await self.db.execute(stmt)).all())

    async def pending(self, case_id: uuid.UUID) -> builtins.list[datetime]:
        stmt = (
            select(Timer.due_at)
            .where(
                Timer.kind == DESK_WAKE_TIMER,
                Timer.subject_type == DESK_CASE_SUBJECT,
                Timer.subject_id == case_id,
                Timer.status == TimerStatus.PENDING.value,
            )
            .order_by(Timer.due_at)
        )
        return list((await self.db.execute(stmt)).scalars())


@dataclass(frozen=True)
class DeskRepositories:
    """Everything the desk runtime and the case service touch, on one tenant session."""

    cases: DeskCaseRepository
    links: DeskCaseLinkRepository
    turns: DeskTurnRepository
    wakes: DeskWakeRepository
    features: AIFeatureSettingRepository
    audit: AuditRepository
    events: EventRepository
    # The tenant session itself: the gates (`AIGateway`, `ApprovalService`) and desks' snapshot
    # readers assemble their repositories on the same transaction.
    session: AsyncSession

    @classmethod
    def on(cls, session: AsyncSession) -> DeskRepositories:
        return cls(
            cases=DeskCaseRepository(session),
            links=DeskCaseLinkRepository(session),
            turns=DeskTurnRepository(session),
            wakes=DeskWakeRepository(session),
            features=AIFeatureSettingRepository(session),
            audit=AuditRepository(session),
            events=EventRepository(session),
            session=session,
        )

    def repo[R](self, factory: Callable[[AsyncSession], R]) -> R:
        """Any repository on this transaction (desk snapshots read other modules' records)."""
        return factory(self.session)
