"""Next steps on a record (screen AI-10; ADR 0211): the desks' deterministic open items.

This is the manual twin of the desks' planning: each desk's `snapshot()` and `open_items()` run on
the request's transaction. No model, selector, `candidates()`, queue or write is ever involved, so
it works with every AI switch off. Cases, when they exist, only add what is happening to each item.
"""

from __future__ import annotations

import uuid
from collections.abc import Callable

from app.ai.desks.base import CaseRef, Desk
from app.ai.desks.registry import DeskRegistry, desks
from app.core import clock, copy
from app.core.ai_features import AIMode
from app.core.desk_constants import DeskCaseStatus, DeskKey
from app.core.exceptions import NotFoundError
from app.core.subjects import SubjectType
from app.core.tenancy import TenantContext
from app.db.session import DbSession
from app.models.desk import DeskCase
from app.repositories.desk import DeskRepositories
from app.repositories.records import MemberDirectory
from app.repositories.subjects import SubjectRepository
from app.schemas.desk import NextStepItemRead, NextStepsRead
from app.services.ai_feature_service import AIFeatureService
from app.services.desk_case_service import item_read
from app.services.desk_case_view import newest_by_item, plan_item_read


class _Scope:
    """`DeskScope` over the request's transaction."""

    def __init__(self, ctx: TenantContext, repos: DeskRepositories) -> None:
        self._ctx = ctx
        self._repos = repos

    @property
    def ctx(self) -> TenantContext:
        return self._ctx

    def repo[R](self, factory: Callable[[DbSession], R]) -> R:
        return self._repos.repo(factory)


class NextStepsService:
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

    async def for_record(
        self, subject_type: SubjectType, subject_id: uuid.UUID, *, desk: DeskKey | None
    ) -> NextStepsRead:
        found = await self._r.repo(SubjectRepository).get(subject_type, subject_id)
        if found is None:
            raise NotFoundError(
                copy.DESK_OVERVIEW["record_not_found"], details={"code": "not_found"}
            )
        now = clock.now()
        order = list(DeskKey)
        covering: list[Desk] = sorted(
            (
                d
                for d in self._registry.all()
                if d.subject_type == subject_type and (desk is None or d.key == desk)
            ),
            key=lambda d: order.index(d.key),
        )
        scope = _Scope(self._ctx, self._r)
        cases: dict[DeskKey, DeskCase] = {}
        for d in covering:
            case = await self._r.cases.for_record(d.key.value, subject_type.value, subject_id)
            if case is not None:
                cases[d.key] = case
        ids = [c.id for c in cases.values()]
        approvals = await self._r.turns.approvals_for_cases(ids)
        tasks = await self._r.turns.tasks_for_cases(ids)
        latest = await self._r.turns.newest_completed(ids)
        people = sorted(
            {a.decided_by for rows in approvals.values() for a in rows if a.decided_by is not None}
        )
        members = await self._r.repo(MemberDirectory).by_ids(people) if people else {}
        names = {uid: m.full_name for uid, m in members.items()}

        items: list[NextStepItemRead] = []
        planning = False
        for d in covering:
            case = cases.get(d.key)
            ref = CaseRef(
                id=case.id if case else uuid.UUID(int=0),
                tenant_id=self._ctx.tenant_id,
                desk=d.key,
                subject_type=subject_type.value,
                subject_id=subject_id,
            )
            snapshot = await d.snapshot(scope, ref, now=now)
            raw = sorted(
                (i.model_dump(mode="json") for i in d.open_items(snapshot, now=now)),
                key=lambda i: (int(i.get("priority", 100)), str(i["key"])),
            )
            open_keys = {str(i["key"]) for i in raw}
            by_approval = newest_by_item(approvals.get(case.id, []), case.id) if case else {}
            by_task = newest_by_item(tasks.get(case.id, []), case.id) if case else {}
            turn = latest.get(case.id) if case else None
            for r in raw:
                key = str(r["key"])
                plan = plan_item_read(
                    item_read(r),
                    approval=by_approval.get(key),
                    task=by_task.get(key),
                    names=names,
                    turn=turn,
                    open_keys=open_keys,
                    now=now,
                )
                items.append(NextStepItemRead(**plan.model_dump(), desk=d.key, desk_name=d.name))
            if (
                case is not None
                and case.status == DeskCaseStatus.ACTIVE.value
                and await self._features.mode(d.feature) is AIMode.ON
            ):
                planning = True
        return NextStepsRead(
            subject_type=subject_type.value,
            subject_id=subject_id,
            items=items,
            ai_planning=planning,
            generated_at=now,
        )
