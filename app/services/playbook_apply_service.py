"""Apply a playbook to a shipment (TSK-04, ADR 0390).

Each step becomes a task on the shipment, created through `ShipmentCoordinator.apply(TaskAdded)`
(ADR 0002) with `source=playbook` and `dedupe_key=playbook:<playbook>:<step>`, so applying twice
never adds a task twice. A step whose anchor date isn't known yet is skipped. The due date is the
anchor's calendar day in the workspace time zone plus the step's offset, at the step's hour.
"""

from __future__ import annotations

import uuid
from datetime import UTC, datetime, time, timedelta
from zoneinfo import ZoneInfo, ZoneInfoNotFoundError

from app.core import copy
from app.core.constants import AuditAction
from app.core.copy.playbook_apply import PLAYBOOK_APPLY
from app.core.diff import changes_between
from app.core.exceptions import ConflictError, NotFoundError
from app.core.record_constants import PlaybookAnchor
from app.core.shipment_constants import (
    TERMINAL_STATUSES,
    MilestoneCode,
    ShipmentStatus,
    TaskAssigneeType,
    TaskSource,
)
from app.core.subjects import SubjectType
from app.core.tenancy import TenantContext
from app.models.shipment import Booking, Milestone, Shipment
from app.models.task import TaskChecklistItem
from app.repositories.activity import AuditRepository
from app.repositories.identity import TenantRepository
from app.repositories.playbook import PlaybookRepository
from app.repositories.records import MemberDirectory, TaskRecordRepository
from app.repositories.shipment import BookingRepository, MilestoneRepository, ShipmentRepository
from app.schemas.playbook_apply import (
    PlaybookApplyResult,
    PlaybookSkippedStep,
    PlaybookSkipReason,
)
from app.schemas.playbooks import OWNER, PlaybookStepRead
from app.schemas.records import TaskRead
from app.schemas.shipment import TaskCreate as ShipmentTaskCreate
from app.services.record_support import jsonable
from app.services.shipments.coordinator import ShipmentCoordinator
from app.services.shipments.proposals import TaskAdded
from app.services.subject_access import SubjectAccess
from app.services.task_service import SUBJECT as TASK_SUBJECT
from app.services.task_service import TaskService

SHIPMENT = "shipment"
_UTC_ZONE = ZoneInfo("UTC")


def resolve_due(
    anchor_at: datetime | None, offset_days: int, at_hour: int, tz: ZoneInfo
) -> datetime | None:
    """`at_hour`:00 local on the anchor's local calendar day plus `offset_days`, as UTC."""
    if anchor_at is None:
        return None
    if anchor_at.tzinfo is None:
        anchor_at = anchor_at.replace(tzinfo=UTC)
    day = anchor_at.astimezone(tz).date() + timedelta(days=offset_days)
    return datetime.combine(day, time(hour=at_hour), tzinfo=tz).astimezone(UTC)


def anchor_dates(
    shipment: Shipment, booking: Booking | None, delivered: Milestone | None
) -> dict[PlaybookAnchor, datetime | None]:
    """Every anchor's date on this shipment (None when not known yet). ETD and ETA come from the
    current booking, else the shipment's own."""
    return {
        PlaybookAnchor.BOOKING_CONFIRMED: booking.confirmed_at if booking else None,
        PlaybookAnchor.SI_CUTOFF: booking.si_cutoff if booking else None,
        PlaybookAnchor.VGM_CUTOFF: booking.vgm_cutoff if booking else None,
        PlaybookAnchor.CY_CUTOFF: booking.cy_cutoff if booking else None,
        PlaybookAnchor.ETD: (booking.etd if booking else None) or shipment.etd,
        PlaybookAnchor.ETA: (booking.eta if booking else None) or shipment.eta,
        PlaybookAnchor.DELIVERED: delivered.actual_at if delivered else None,
    }


def _zone(name: str | None) -> ZoneInfo:
    try:
        return ZoneInfo(name or "UTC")
    except (ZoneInfoNotFoundError, ValueError):
        return _UTC_ZONE


def dedupe_key(playbook_id: uuid.UUID, step_id: uuid.UUID) -> str:
    return f"playbook:{playbook_id}:{step_id}"


class PlaybookApplyService:
    def __init__(
        self,
        ctx: TenantContext,
        access: SubjectAccess,
        playbooks: PlaybookRepository,
        shipments: ShipmentRepository,
        bookings: BookingRepository,
        milestones: MilestoneRepository,
        tenants: TenantRepository,
        members: MemberDirectory,
        tasks: TaskRecordRepository,
        coordinator: ShipmentCoordinator,
        task_reads: TaskService,
        audit: AuditRepository,
    ) -> None:
        self._ctx = ctx
        self._access = access
        self._playbooks = playbooks
        self._shipments = shipments
        self._bookings = bookings
        self._milestones = milestones
        self._tenants = tenants
        self._members = members
        self._tasks = tasks
        self._coordinator = coordinator
        self._task_reads = task_reads
        self._audit = audit

    async def apply(self, shipment_id: uuid.UUID, playbook_id: uuid.UUID) -> PlaybookApplyResult:
        await self._access.require(SubjectType.SHIPMENT, shipment_id, write=True)
        # Lock order: the shipment first (the coordinator takes the same lock), never tasks.
        shipment = await self._shipments.get_live(shipment_id, lock=True)
        if shipment is None:
            raise NotFoundError(
                copy.SHIPMENT["not_found"], context={"shipment_id": str(shipment_id)}
            )
        playbook = await self._playbooks.get_one(playbook_id)
        if playbook is None or playbook.archived_at is not None:
            raise NotFoundError(copy.PLAYBOOKS["not_found"])
        if ShipmentStatus(shipment.status) in TERMINAL_STATUSES:
            # The coordinator's own answer, given even when every step would be skipped.
            raise ConflictError(copy.SHIPMENT["closed"], details={"code": "shipment_closed"})

        steps = [PlaybookStepRead.model_validate(s) for s in playbook.steps]
        delivered = await self._milestones.get_by_code(shipment.id, MilestoneCode.DELIVERED.value)
        anchors = anchor_dates(shipment, await self._bookings.current_for(shipment.id), delivered)
        tenant = await self._tenants.get(self._ctx.tenant_id)
        zone = _zone(tenant.timezone if tenant else None)
        owner = await self._active_member(shipment.owner_user_id)
        wanted = {uuid.UUID(s.assignee) for s in steps if s.assignee not in (None, OWNER)}
        active = set(await self._members.by_ids(sorted(wanted)))

        created_ids: list[uuid.UUID] = []
        skipped: list[PlaybookSkippedStep] = []
        for step in steps:
            due = resolve_due(anchors[step.anchor], step.offset_days, step.at_hour, zone)
            if due is None:
                skipped.append(
                    PlaybookSkippedStep(step_id=step.id, reason=PlaybookSkipReason.ANCHOR_UNKNOWN)
                )
                continue
            assignee: uuid.UUID | None = None
            if step.assignee == OWNER:
                assignee = owner
            elif step.assignee is not None and uuid.UUID(step.assignee) in active:
                assignee = uuid.UUID(step.assignee)
            result = await self._coordinator.apply(
                shipment.id,
                TaskAdded(
                    task=ShipmentTaskCreate(
                        title=step.title,
                        assignee_type=TaskAssigneeType.HUMAN,
                        assignee_user_id=assignee,
                        due_at=due,
                    ),
                    source=TaskSource.PLAYBOOK,
                    dedupe_key=dedupe_key(playbook.id, step.id),
                ),
            )
            if not result.changed or result.subject_id is None:
                skipped.append(
                    PlaybookSkippedStep(step_id=step.id, reason=PlaybookSkipReason.ALREADY_APPLIED)
                )
                continue
            await self._finish_task(result.subject_id, step)
            created_ids.append(result.subject_id)

        await self._audit.record(
            self._ctx,
            action=AuditAction.UPDATE,
            subject_type=SHIPMENT,
            subject_id=shipment.id,
            summary=PLAYBOOK_APPLY["applied"].format(
                name=playbook.name, created=len(created_ids), skipped=len(skipped)
            )[:500],
            changes={
                "playbook": {"from": None, "to": playbook.name},
                "tasks_created": {"from": 0, "to": len(created_ids)},
                "steps_skipped": {"from": 0, "to": len(skipped)},
            },
        )
        created: list[TaskRead] = [await self._task_reads.get(i) for i in created_ids]
        return PlaybookApplyResult(created=created, skipped=skipped)

    async def _active_member(self, user_id: uuid.UUID | None) -> uuid.UUID | None:
        if user_id is None:
            return None
        return user_id if user_id in await self._members.by_ids([user_id]) else None

    async def _finish_task(self, task_id: uuid.UUID, step: PlaybookStepRead) -> None:
        """What the coordinator doesn't write: the task's priority, checklist and its own audit
        entry (the same as a task made by hand on a shipment)."""
        task = await self._tasks.get_any(task_id, lock=True)
        assert task is not None
        task.priority = step.priority.value
        for position, label in enumerate(step.checklist, start=1):
            await self._tasks.add_item(
                TaskChecklistItem(
                    tenant_id=self._ctx.tenant_id, task_id=task.id, position=position, label=label
                )
            )
        await self._tasks.flush()
        await self._tasks.refresh(task)
        snapshot = {
            k: jsonable(getattr(task, k))
            for k in ("title", "assignee_user_id", "due_at", "status", "priority")
        }
        await self._audit.record(
            self._ctx,
            action=AuditAction.CREATE,
            subject_type=TASK_SUBJECT,
            subject_id=task.id,
            summary=copy.RECORD_EVENT_LINES["task.created"].format(title=task.title)[:500],
            changes=changes_between({}, snapshot),
        )
