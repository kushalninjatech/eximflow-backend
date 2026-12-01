"""Tasks on any record: my tasks, team tasks, a record's tasks (TSK-01, TSK-02, ADR 0075).

A task on a shipment is part of the shipment (ADR 0002): its title, details, assignee, due date
and status change only through `ShipmentCoordinator.apply` (`TaskAdded` / `TaskUpdated`), so the
shipment's version, events, risk and closed-shipment rules hold whichever code wrote them (this
API, timers, tracking, the exception planner); `GET /tasks?subject_type=shipment&subject_id=` and
the shipment's `open_tasks` show the same rows. Priority, reminders and the checklist belong to
the task alone and are written here.

Every write records an audit entry on the task (`subject_type=task`) with field-level changes and
a domain event; notifications (assignment, reminders) are produced from those events.
"""

from __future__ import annotations

import builtins
import uuid
from collections.abc import Sequence
from dataclasses import dataclass
from datetime import datetime
from enum import Enum
from typing import Any

from app.core import clock, copy
from app.core.constants import AuditAction
from app.core.diff import changes_between
from app.core.exceptions import BadRequestError, NotFoundError
from app.core.http import ensure_version
from app.core.record_constants import MAX_CHECKLIST_ITEMS, RecordTimer, TaskPriority
from app.core.shipment_constants import (
    OPEN_TASK_STATUSES,
    TaskAssigneeType,
    TaskSource,
    TaskStatus,
)
from app.core.subjects import SubjectType
from app.core.tenancy import TenantContext
from app.models.task import Task, TaskChecklistItem
from app.repositories.activity import AuditRepository, EventRepository
from app.repositories.records import MemberDirectory, TaskFilters, TaskRecordRepository
from app.repositories.reliability import TimerRepository
from app.schemas.pagination import Page
from app.schemas.records import (
    ChecklistItemCreate,
    ChecklistItemRead,
    ChecklistItemUpdate,
    TaskCreate,
    TaskRead,
    TaskUpdate,
)
from app.schemas.shipment import TaskCreate as ShipmentTaskCreate
from app.schemas.shipment import TaskUpdate as ShipmentTaskUpdate
from app.services.record_support import ensure_can_see_archived, jsonable, subject_ref
from app.services.shipments.coordinator import ShipmentCoordinator
from app.services.shipments.proposals import TaskAdded, TaskUpdated
from app.services.subject_access import Subject, SubjectAccess, ensure_not_archived

SUBJECT = "task"
# Fields the shipment coordinator owns on a shipment task.
_COORDINATOR_FIELDS = ("title", "detail", "assignee_user_id", "due_at", "status")
_AUDITED = (
    "title",
    "detail",
    "assignee_user_id",
    "due_at",
    "remind_at",
    "status",
    "priority",
)
_CLOSED = (TaskStatus.DONE.value, TaskStatus.CANCELLED.value)


@dataclass(frozen=True)
class TaskListQuery:
    assignee: uuid.UUID | None = None
    unassigned: bool = False
    statuses: Sequence[TaskStatus] = ()
    open_only: bool = False
    due_before: datetime | None = None
    subject_type: SubjectType | None = None
    subject_id: uuid.UUID | None = None
    include_archived: bool = False


def _snapshot(task: Task) -> dict[str, Any]:
    return {k: jsonable(getattr(task, k)) for k in _AUDITED}


class TaskService:
    def __init__(
        self,
        ctx: TenantContext,
        access: SubjectAccess,
        tasks: TaskRecordRepository,
        members: MemberDirectory,
        coordinator: ShipmentCoordinator,
        audit: AuditRepository,
        events: EventRepository,
        timers: TimerRepository,
    ) -> None:
        self._ctx = ctx
        self._access = access
        self._tasks = tasks
        self._members = members
        self._coordinator = coordinator
        self._audit = audit
        self._events = events
        self._timers = timers

    # ---------------------------------------------------------------- read

    async def list(
        self, query: TaskListQuery, *, cursor: str | None, limit: int | None
    ) -> Page[TaskRead]:
        ensure_can_see_archived(self._access.permissions, query.include_archived)
        record_types: list[str] | None = None
        if query.subject_type is not None and query.subject_id is not None:
            await self._access.require(query.subject_type, query.subject_id)
        elif query.subject_type is not None:
            self._access.require_kind(query.subject_type)
        else:
            record_types = [t.value for t in self._access.readable()]
        rows, next_cursor = await self._tasks.search(
            TaskFilters(
                assignee_id=query.assignee,
                unassigned=query.unassigned,
                statuses=[s.value for s in query.statuses],
                open_only=query.open_only,
                due_before=query.due_before,
                record_type=query.subject_type.value if query.subject_type else None,
                record_id=query.subject_id,
                record_types=record_types,
                include_archived=query.include_archived,
            ),
            cursor=cursor,
            limit=limit,
        )
        return Page(items=await self._reads(rows), next_cursor=next_cursor)

    async def get(self, task_id: uuid.UUID) -> TaskRead:
        task = await self._require(task_id)
        await self._access.require(SubjectType(task.record_type), task.record_id)
        return (await self._reads([task]))[0]

    # ---------------------------------------------------------------- write

    async def create(self, data: TaskCreate) -> TaskRead:
        subject = await self._access.require(data.subject_type, data.subject_id, write=True)
        if data.assignee_user_id is not None:
            await self._require_member(data.assignee_user_id)
        if data.remind_at is not None and data.remind_at <= clock.now():
            raise BadRequestError(copy.TASKS["remind_in_past"])
        if subject.type is SubjectType.SHIPMENT:
            result = await self._coordinator.apply(
                subject.id,
                TaskAdded(
                    task=ShipmentTaskCreate(
                        title=data.title,
                        detail=data.detail,
                        assignee_type=TaskAssigneeType.HUMAN,
                        assignee_user_id=data.assignee_user_id,
                        due_at=data.due_at,
                        subject_type=data.about_type,
                        subject_id=data.about_id,
                    )
                ),
            )
            assert result.subject_id is not None
            task = await self._tasks.get_any(result.subject_id, lock=True)
            assert task is not None
            task.priority = data.priority.value
            task.remind_at = data.remind_at
        else:
            task = await self._tasks.add(
                Task(
                    tenant_id=self._ctx.tenant_id,
                    record_type=subject.type.value,
                    record_id=subject.id,
                    subject_type=data.about_type,
                    subject_id=data.about_id,
                    title=data.title,
                    detail=data.detail,
                    assignee_type=TaskAssigneeType.HUMAN.value,
                    assignee_user_id=data.assignee_user_id,
                    due_at=data.due_at,
                    remind_at=data.remind_at,
                    priority=data.priority.value,
                    created_by=self._ctx.actor_id,
                    updated_by=self._ctx.actor_id,
                )
            )
        for position, label in enumerate(data.checklist, start=1):
            await self._tasks.add_item(
                TaskChecklistItem(
                    tenant_id=self._ctx.tenant_id, task_id=task.id, position=position, label=label
                )
            )
        await self._tasks.flush()
        await self._schedule_reminder(task)
        await self._audit.record(
            self._ctx,
            action=AuditAction.CREATE,
            subject_type=SUBJECT,
            subject_id=task.id,
            summary=copy.RECORD_EVENT_LINES["task.created"].format(title=task.title)[:500],
            changes=changes_between({}, _snapshot(task)),
        )
        if subject.type is not SubjectType.SHIPMENT:
            # Shipment tasks: the coordinator already told (`shipment.task_added`).
            await self._event("task.created", task, fields=sorted(_AUDITED))
        return await self._read(task)

    async def update(
        self, task_id: uuid.UUID, data: TaskUpdate, *, expected_version: int
    ) -> TaskRead:
        # No lock yet: a shipment task's coordinator locks the shipment first (lock order).
        current = await self._writable(task_id, expected_version, lock=False)
        values = data.model_dump(exclude_unset=True)
        if values.get("assignee_user_id") is not None:
            await self._require_member(values["assignee_user_id"])
        if values.get("remind_at") is not None and values["remind_at"] <= clock.now():
            raise BadRequestError(copy.TASKS["remind_in_past"])
        is_shipment = current.record_type == SubjectType.SHIPMENT.value
        before = _snapshot(current)
        coordinator_changes = {k: v for k, v in values.items() if k in _COORDINATOR_FIELDS}
        if is_shipment and coordinator_changes:
            # Lock order: the coordinator locks the shipment, then the task is locked below.
            await self._coordinator.apply(
                current.record_id,
                TaskUpdated(task_id=current.id, changes=ShipmentTaskUpdate(**coordinator_changes)),
            )
        task = await self._tasks.get_any(task_id, lock=True)
        assert task is not None
        ensure_version(expected_version, task.version)
        now = clock.now()
        for key, value in values.items():
            if is_shipment and key in _COORDINATOR_FIELDS:
                continue
            setattr(task, key, value.value if isinstance(value, Enum) else value)
        if not is_shipment and "status" in values:
            task.completed_at = now if task.status in _CLOSED else None
        if task.status in _CLOSED:
            task.remind_at = None
        diff = changes_between(before, _snapshot(task))
        if not diff:
            return await self._read(task)
        task.version += 1
        task.updated_by = self._ctx.actor_id
        await self._tasks.flush()
        if "remind_at" in diff:
            await self._schedule_reminder(task)
        await self._audit.record(
            self._ctx,
            action=AuditAction.UPDATE,
            subject_type=SUBJECT,
            subject_id=task.id,
            summary=copy.RECORD_EVENT_LINES["task.updated"].format(title=task.title)[:500],
            changes=diff,
        )
        if not (is_shipment and coordinator_changes):
            await self._event("task.updated", task, fields=sorted(diff))
        return await self._read(task)

    async def archive(self, task_id: uuid.UUID, *, expected_version: int) -> None:
        task = await self._writable(task_id, expected_version)
        task.archived_at = clock.now()
        await self._archive_change(task, archived=True)

    async def restore(self, task_id: uuid.UUID) -> TaskRead:
        ensure_can_see_archived(self._access.permissions, True)
        task = await self._tasks.get_any(task_id, lock=True)
        if task is None:
            raise NotFoundError(copy.TASKS["not_found"])
        await self._access.require(SubjectType(task.record_type), task.record_id, write=True)
        if task.archived_at is None:
            raise BadRequestError(copy.ARCHIVE["not_archived"])
        task.archived_at = None
        await self._archive_change(task, archived=False)
        return await self._read(task)

    async def _archive_change(self, task: Task, *, archived: bool) -> None:
        task.version += 1
        task.updated_by = self._ctx.actor_id
        await self._tasks.flush()
        event = "task.archived" if archived else "task.restored"
        await self._audit.record(
            self._ctx,
            action=AuditAction.ARCHIVE if archived else AuditAction.RESTORE,
            subject_type=SUBJECT,
            subject_id=task.id,
            summary=copy.RECORD_EVENT_LINES[event].format(title=task.title)[:500],
            changes={
                "archived_at": {
                    "from": None if archived else "archived",
                    "to": jsonable(task.archived_at),
                }
            },
        )
        await self._event(event, task, fields=["archived_at"])

    # ---------------------------------------------------------------- checklist

    async def add_item(
        self, task_id: uuid.UUID, data: ChecklistItemCreate, *, expected_version: int
    ) -> TaskRead:
        task = await self._writable(task_id, expected_version)
        if await self._tasks.count_items(task.id) >= MAX_CHECKLIST_ITEMS:
            raise BadRequestError(copy.TASKS["too_many_items"].format(limit=MAX_CHECKLIST_ITEMS))
        item = await self._tasks.add_item(
            TaskChecklistItem(
                tenant_id=self._ctx.tenant_id,
                task_id=task.id,
                position=await self._tasks.next_position(task.id),
                label=data.label,
            )
        )
        await self._checklist_changed(
            task, {f"checklist.{item.id}": {"from": None, "to": item.label}}
        )
        return await self._read(task)

    async def update_item(
        self,
        task_id: uuid.UUID,
        item_id: uuid.UUID,
        data: ChecklistItemUpdate,
        *,
        expected_version: int,
    ) -> TaskRead:
        task = await self._writable(task_id, expected_version)
        item = await self._item(task.id, item_id)
        before = {"label": item.label, "done": item.done, "position": item.position}
        values = data.model_dump(exclude_unset=True)
        if "label" in values:
            item.label = values["label"]
        if "position" in values:
            item.position = values["position"]
        if "done" in values and values["done"] != item.done:
            item.done = values["done"]
            item.done_at = clock.now() if item.done else None
            item.done_by = self._ctx.actor_id if item.done else None
        after = {"label": item.label, "done": item.done, "position": item.position}
        diff = {f"checklist.{item.id}.{k}": v for k, v in changes_between(before, after).items()}
        if diff:
            await self._checklist_changed(task, diff)
        return await self._read(task)

    async def remove_item(
        self, task_id: uuid.UUID, item_id: uuid.UUID, *, expected_version: int
    ) -> TaskRead:
        task = await self._writable(task_id, expected_version)
        item = await self._item(task.id, item_id)
        label = item.label
        await self._tasks.remove_item(item)
        await self._checklist_changed(task, {f"checklist.{item_id}": {"from": label, "to": None}})
        return await self._read(task)

    async def _item(self, task_id: uuid.UUID, item_id: uuid.UUID) -> TaskChecklistItem:
        item = await self._tasks.checklist_item(task_id, item_id)
        if item is None:
            raise NotFoundError(copy.TASKS["item_not_found"])
        return item

    async def _writable(
        self, task_id: uuid.UUID, expected_version: int, *, lock: bool = True
    ) -> Task:
        """A task the caller may change: its record's write access first (403/404, so nothing
        leaks), then not archived (409, restore it first), then the `If-Match` version (412)."""
        task = await self._require(task_id, lock=lock)
        await self._access.require(SubjectType(task.record_type), task.record_id, write=True)
        ensure_not_archived(task.archived_at)
        ensure_version(expected_version, task.version)
        return task

    async def _checklist_changed(self, task: Task, diff: dict[str, Any]) -> None:
        task.version += 1
        task.updated_by = self._ctx.actor_id
        await self._tasks.flush()
        await self._audit.record(
            self._ctx,
            action=AuditAction.UPDATE,
            subject_type=SUBJECT,
            subject_id=task.id,
            summary=copy.RECORD_EVENT_LINES["task.updated"].format(title=task.title)[:500],
            changes=diff,
        )
        await self._event("task.updated", task, fields=["checklist"])

    # ---------------------------------------------------------------- reminders (timer)

    async def reminder_due(self, task_id: uuid.UUID, *, due_at: datetime) -> bool:
        """The `task.reminder` timer fired. Stale reminders (moved, cleared, task closed or
        archived) do nothing. Returns whether a reminder went out."""
        task = await self._tasks.get_live(task_id)
        if (
            task is None
            or task.remind_at is None
            or task.remind_at != due_at
            or task.status not in {s.value for s in OPEN_TASK_STATUSES}
        ):
            return False
        recipient = task.assignee_user_id or task.created_by
        if recipient is None:
            return False
        await self._events.append(
            self._ctx,
            type="task.reminder_due",
            subject_type=SUBJECT,
            subject_id=task.id,
            payload={
                "task_id": str(task.id),
                "title": task.title,
                "due_at": task.due_at.isoformat() if task.due_at else None,
                "recipient_id": str(recipient),
                "record_type": task.record_type,
                "record_id": str(task.record_id),
                "audience_user_ids": [str(recipient)],
            },
        )
        return True

    async def _schedule_reminder(self, task: Task) -> None:
        if task.remind_at is None or task.status in _CLOSED:
            return
        await self._timers.schedule(
            tenant_id=self._ctx.tenant_id,
            kind=RecordTimer.TASK_REMINDER.value,
            subject_type=SUBJECT,
            subject_id=task.id,
            due_at=task.remind_at,
            dedupe_key=f"{RecordTimer.TASK_REMINDER.value}:{task.id}:{int(task.remind_at.timestamp())}",
        )

    # ---------------------------------------------------------------- helpers

    async def _require(self, task_id: uuid.UUID, *, lock: bool = False) -> Task:
        """The task, archived or not (an archived task stays readable by id)."""
        task = await self._tasks.get_any(task_id, lock=lock)
        if task is None:
            raise NotFoundError(copy.TASKS["not_found"], context={"task_id": str(task_id)})
        return task

    async def _require_member(self, user_id: uuid.UUID) -> None:
        if user_id not in await self._members.by_ids([user_id]):
            raise BadRequestError(copy.TASKS["assignee_not_member"])

    async def _event(self, type_: str, task: Task, *, fields: Sequence[str]) -> None:
        await self._events.append(
            self._ctx,
            type=type_,
            subject_type=SUBJECT,
            subject_id=task.id,
            payload={
                "task_id": str(task.id),
                "title": task.title,
                "status": task.status,
                "assignee_user_id": str(task.assignee_user_id) if task.assignee_user_id else None,
                "record_type": task.record_type,
                "record_id": str(task.record_id),
                "fields": list(fields),
            },
        )

    async def _read(self, task: Task) -> TaskRead:
        await self._tasks.refresh(task)
        return (await self._reads([task]))[0]

    async def _reads(self, tasks: Sequence[Task]) -> builtins.list[TaskRead]:
        subjects = await self._access.visible(
            (SubjectType(t.record_type), t.record_id) for t in tasks
        )
        checklists = await self._tasks.checklists([t.id for t in tasks])
        now = clock.now()
        open_statuses = {s.value for s in OPEN_TASK_STATUSES}
        out: builtins.list[TaskRead] = []
        for t in tasks:
            items = checklists.get(t.id, [])
            subject: Subject | None = subjects.get((SubjectType(t.record_type), t.record_id))
            out.append(
                TaskRead(
                    id=t.id,
                    subject=subject_ref(subject),
                    subject_type=SubjectType(t.record_type),
                    subject_id=t.record_id,
                    about_type=t.subject_type,
                    about_id=t.subject_id,
                    title=t.title,
                    detail=t.detail,
                    assignee_type=TaskAssigneeType(t.assignee_type),
                    assignee_user_id=t.assignee_user_id,
                    status=TaskStatus(t.status),
                    status_label=copy.TASK_STATUS_LABELS.get(t.status, t.status),
                    priority=TaskPriority(t.priority),
                    due_at=t.due_at,
                    remind_at=t.remind_at,
                    completed_at=t.completed_at,
                    overdue=t.due_at is not None and t.due_at < now and t.status in open_statuses,
                    source=TaskSource(t.source),
                    checklist=[ChecklistItemRead.model_validate(i) for i in items],
                    checklist_done=sum(1 for i in items if i.done),
                    checklist_total=len(items),
                    archived_at=t.archived_at,
                    version=t.version,
                    created_at=t.created_at,
                    created_by=t.created_by,
                )
            )
        return out
