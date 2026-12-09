"""`AIGateway`: the one door through which AI changes our own records (ADR 0210 §4.4, ADR 0211).

Desks never write record tables. Their internal writes are typed commands submitted here:

- a command must be registered (`AICommandRegistry`) and on the calling desk's allow-list;
  anything else is refused with 403 `ai_command_not_allowed` and the refusal is audited;
- every command runs at the versions the desk's snapshot read (`VersionBook`); a record that
  changed since raises `StaleRecordError` (409 `stale_record`) and the turn re-plans;
- commands run through the module's normal writer (for shipments, `ShipmentCoordinator`: one
  writer, ADR 0002) with the audit actor `ai:<desk>_desk`.

Only four shipment commands exist for AI actors: add a task, update a task the same desk case
created, refresh risk, refresh required documents. Any other change to a record becomes an
`apply_record_change` approval a person decides (`app/services/record_changes.py`). Modules
register further commands for their aggregates with `commands.register`.
"""

from __future__ import annotations

import uuid
from collections.abc import Awaitable, Callable, Iterable, Mapping
from dataclasses import dataclass
from typing import Annotated, Any

from pydantic import BaseModel, StringConstraints, ValidationError

from app.core import copy
from app.core.constants import ActorType, AuditAction
from app.core.desk_constants import HANDOFF_COMMAND, HANDOFF_EVENT, DeskKey
from app.core.exceptions import (
    BadRequestError,
    ConflictError,
    PermissionDeniedError,
    PreconditionFailedError,
)
from app.core.logging import get_logger
from app.core.shipment_constants import TaskSource
from app.core.tenancy import TenantContext
from app.db.session import DbSession
from app.repositories.activity import AuditRepository, EventRepository
from app.repositories.shipment import ShipmentRepositories
from app.schemas.common import StrictModel
from app.schemas.shipment import TaskCreate, TaskUpdate
from app.services.shipments.coordinator import ApplyResult, ShipmentCoordinator
from app.services.shipments.proposals import (
    RequirementsRefreshRequested,
    RiskRefreshRequested,
    ShipmentProposal,
    TaskAdded,
    TaskUpdated,
)

log = get_logger("ai_gateway")

SUBJECT = "ai_command"
SHIPMENT = "shipment"


@dataclass(frozen=True, slots=True)
class AIActor:
    """Who is writing: a desk turn (desk, case, turn) or a job."""

    desk: DeskKey | None = None
    job: str | None = None
    case_id: uuid.UUID | None = None
    turn_id: uuid.UUID | None = None

    @property
    def label(self) -> str:
        """The audit actor, `ai:<desk>_desk` or `ai:<job>`."""
        if self.desk is not None:
            return f"ai:{self.desk.value}_desk"
        return f"ai:{self.job or 'job'}"

    @property
    def request_id(self) -> str:
        parts = [self.label]
        if self.case_id is not None:
            parts.append(str(self.case_id))
        if self.turn_id is not None:
            parts.append(str(self.turn_id))
        return ":".join(parts)[:128]

    @property
    def dedupe_prefix(self) -> str:
        """Dedupe keys of what this case creates start with this (so it can find its own)."""
        return f"desk:{self.case_id}:" if self.case_id is not None else f"{self.label}:"

    def context(self, tenant_id: uuid.UUID) -> TenantContext:
        return TenantContext(
            tenant_id=tenant_id,
            actor_type=ActorType.AI,
            actor_id=None,
            request_id=self.request_id,
        )


def written_by_case(ctx: TenantContext, case_id: uuid.UUID) -> bool:
    """Was this write made by a turn of that case? (A desk's own writes don't wake it.)"""
    return (
        ctx.actor_type is ActorType.AI
        and ctx.request_id is not None
        and ctx.request_id.startswith("ai:")
        and str(case_id) in ctx.request_id
    )


class VersionBook:
    """The version of each record a turn read; advanced by the turn's own writes, so a turn that
    writes twice to one shipment sees consecutive versions."""

    def __init__(self, versions: Iterable[tuple[str, uuid.UUID, int]] = ()) -> None:
        self._versions: dict[tuple[str, uuid.UUID], int] = {(t, i): v for t, i, v in versions}

    def expected(self, subject_type: str, subject_id: uuid.UUID) -> int:
        version = self._versions.get((subject_type, subject_id))
        if version is None:
            raise BadRequestError(
                copy.DESK_ERRORS["version_unknown"],
                details={"code": "version_unknown", "subject_type": subject_type},
            )
        return version

    def advance(self, subject_type: str, subject_id: uuid.UUID, version: int) -> None:
        self._versions[(subject_type, subject_id)] = version

    def as_list(self) -> list[dict[str, Any]]:
        return [
            {"subject_type": t, "subject_id": str(i), "version": v}
            for (t, i), v in sorted(
                self._versions.items(), key=lambda kv: (kv[0][0], str(kv[0][1]))
            )
        ]


class CommandNotAllowedError(PermissionDeniedError):
    """403 `ai_command_not_allowed`: not a registered command, not on this desk's list, or a
    task this case didn't create."""

    def __init__(self, command: str, reason: str) -> None:
        super().__init__(
            copy.DESK_ERRORS["command_not_allowed"],
            context={"command": command, "reason": reason},
            details={"code": "ai_command_not_allowed", "command": command[:64], "reason": reason},
        )
        self.command = command
        self.reason = reason


class StaleRecordError(ConflictError):
    """409 `stale_record`: the record changed after the snapshot; nothing was written."""

    def __init__(self, subject_type: str, subject_id: uuid.UUID, expected: int) -> None:
        super().__init__(
            copy.DESK_ERRORS["stale_record"],
            details={
                "code": "stale_record",
                "subject_type": subject_type,
                "subject_id": str(subject_id),
                "expected_version": expected,
            },
        )
        self.subject_type = subject_type
        self.subject_id = subject_id


@dataclass(frozen=True, slots=True)
class GatewayResult:
    command: str
    changed: bool
    subject_type: str
    subject_id: uuid.UUID
    # The row the command created or changed (a task), if any.
    ref_id: uuid.UUID | None = None
    version: int | None = None


@dataclass(frozen=True, slots=True)
class CommandCall:
    """What a handler gets."""

    ctx: TenantContext
    session: DbSession
    actor: AIActor
    versions: VersionBook
    dedupe_key: str | None


CommandHandler = Callable[[CommandCall, BaseModel], Awaitable[GatewayResult]]


@dataclass(frozen=True, slots=True)
class AICommand:
    name: str
    args: type[BaseModel]
    handler: CommandHandler


class AICommandRegistry:
    def __init__(self) -> None:
        self._commands: dict[str, AICommand] = {}

    def register(self, command: AICommand) -> None:
        if command.name in self._commands:
            raise ValueError(f"AI command {command.name!r} is already registered")
        self._commands[command.name] = command

    def get(self, name: str) -> AICommand | None:
        return self._commands.get(name)

    def names(self) -> frozenset[str]:
        return frozenset(self._commands)


class AIGateway:
    def __init__(
        self,
        tenant_id: uuid.UUID,
        session: DbSession,
        *,
        registry: AICommandRegistry | None = None,
    ) -> None:
        self._tenant_id = tenant_id
        self._session = session
        self._registry = registry or commands

    async def submit(
        self,
        actor: AIActor,
        command: str,
        args: Mapping[str, Any],
        *,
        versions: VersionBook,
        allowed: frozenset[str] | None,
        dedupe_key: str | None = None,
    ) -> GatewayResult:
        """Run one command for an AI actor. Refusals are audited before they are raised; the
        command itself runs in a savepoint, so a failing command leaves no partial write."""
        ctx = actor.context(self._tenant_id)
        spec = self._registry.get(command)
        if spec is None or (allowed is not None and command not in allowed):
            await self._refuse(ctx, actor, command, "not_allowed")
            raise CommandNotAllowedError(command, "not_allowed")
        try:
            parsed = spec.args.model_validate(dict(args))
        except ValidationError as exc:
            raise BadRequestError(
                copy.DESK_ERRORS["bad_command"],
                details={"code": "bad_command", "command": command, "errors": exc.error_count()},
            ) from exc
        call = CommandCall(ctx, self._session, actor, versions, dedupe_key)
        try:
            async with self._session.begin_nested():
                return await spec.handler(call, parsed)
        except CommandNotAllowedError as exc:
            await self._refuse(ctx, actor, command, exc.reason)
            raise

    async def _refuse(self, ctx: TenantContext, actor: AIActor, command: str, reason: str) -> None:
        log.warning("ai_command_refused", command=command[:64], actor=actor.label, reason=reason)
        await AuditRepository(self._session).record(
            ctx,
            action=AuditAction.REJECT.value,
            subject_type=SUBJECT,
            subject_id=actor.case_id,
            summary=copy.DESK_ERRORS["command_refused_line"].format(
                actor=actor.label, command=command[:64]
            )[:500],
            changes={"command": {"to": command[:64]}, "reason": {"to": reason}},
        )


# ---------------------------------------------------------------- shipment commands


class ShipmentArgs(StrictModel):
    shipment_id: uuid.UUID


class TaskAddArgs(StrictModel):
    shipment_id: uuid.UUID
    task: TaskCreate


class TaskUpdateArgs(StrictModel):
    shipment_id: uuid.UUID
    task_id: uuid.UUID
    changes: TaskUpdate


async def _apply(
    call: CommandCall, shipment_id: uuid.UUID, proposal: ShipmentProposal, command: str
) -> GatewayResult:
    expected = call.versions.expected(SHIPMENT, shipment_id)
    coordinator = ShipmentCoordinator(call.ctx, ShipmentRepositories.from_session(call.session))
    try:
        result: ApplyResult = await coordinator.apply(
            shipment_id, proposal, expected_version=expected
        )
    except PreconditionFailedError as exc:
        raise StaleRecordError(SHIPMENT, shipment_id, expected) from exc
    if result.changed:
        call.versions.advance(SHIPMENT, shipment_id, result.shipment.version)
    return GatewayResult(
        command=command,
        changed=result.changed,
        subject_type=SHIPMENT,
        subject_id=shipment_id,
        ref_id=result.subject_id,
        version=result.shipment.version,
    )


async def task_add(call: CommandCall, args: BaseModel) -> GatewayResult:
    assert isinstance(args, TaskAddArgs)
    if call.dedupe_key is None:
        raise BadRequestError(
            copy.DESK_ERRORS["bad_command"], details={"code": "dedupe_key_required"}
        )
    proposal = TaskAdded(task=args.task, source=TaskSource.AI, dedupe_key=call.dedupe_key)
    return await _apply(call, args.shipment_id, proposal, "shipment.task_add")


async def task_update(call: CommandCall, args: BaseModel) -> GatewayResult:
    """Only a task this same case created (its dedupe key carries the case)."""
    assert isinstance(args, TaskUpdateArgs)
    repos = ShipmentRepositories.from_session(call.session)
    task = await repos.tasks.get_for_shipment(args.shipment_id, args.task_id)
    if (
        task is None
        or task.source != TaskSource.AI.value
        or task.dedupe_key is None
        or not task.dedupe_key.startswith(call.actor.dedupe_prefix)
    ):
        raise CommandNotAllowedError("shipment.task_update", "not_this_case_task")
    proposal = TaskUpdated(task_id=args.task_id, changes=args.changes)
    return await _apply(call, args.shipment_id, proposal, "shipment.task_update")


async def risk_refresh(call: CommandCall, args: BaseModel) -> GatewayResult:
    assert isinstance(args, ShipmentArgs)
    return await _apply(call, args.shipment_id, RiskRefreshRequested(), "shipment.risk_refresh")


async def requirements_refresh(call: CommandCall, args: BaseModel) -> GatewayResult:
    assert isinstance(args, ShipmentArgs)
    return await _apply(
        call, args.shipment_id, RequirementsRefreshRequested(), "shipment.requirements_refresh"
    )


# ---------------------------------------------------------------- desk handoff


class HandoffArgs(StrictModel):
    """Hand the record to another desk (ADR 0210 §4.3): its case on this record wakes, or opens
    when the record is that desk's kind."""

    subject_type: Annotated[str, StringConstraints(pattern=r"^[a-z][a-z_]{1,39}$")]
    subject_id: uuid.UUID
    to_desk: DeskKey
    reason: Annotated[str, StringConstraints(pattern=r"^[a-z][a-z0-9_]{0,47}$")]


async def handoff(call: CommandCall, args: BaseModel) -> GatewayResult:
    assert isinstance(args, HandoffArgs)
    if call.actor.desk is None or args.to_desk is call.actor.desk:
        raise BadRequestError(
            copy.DESK_ERRORS["handoff_to_itself"], details={"code": "handoff_to_itself"}
        )
    line = copy.DESK_ACTIVITY["handoff"].format(
        source=copy.DESK_NAMES[call.actor.desk.value],
        target=copy.DESK_NAMES[args.to_desk.value],
    )
    event = await EventRepository(call.session).append(
        call.ctx,
        type=HANDOFF_EVENT,
        subject_type=args.subject_type,
        subject_id=args.subject_id,
        payload={
            "from_desk": call.actor.desk.value,
            "from_case": str(call.actor.case_id) if call.actor.case_id else None,
            "to_desk": args.to_desk.value,
            "reason": args.reason,
            "line": line,
        },
    )
    return GatewayResult(
        command=HANDOFF_COMMAND,
        changed=True,
        subject_type=args.subject_type,
        subject_id=args.subject_id,
        ref_id=event.id,
    )


# --- #673 tasks.add
# A task for a person on an invoice or an enquiry (`requirement`), the record a desk's case is on
# (ADR 0456). Shipment tasks keep going through `shipment.task_add` (coordinator, ADR 0002). The
# block sits before `default_commands()` so the registry can name it when the module loads.

from typing import Final, Literal  # noqa: E402

from pydantic import AwareDatetime  # noqa: E402

from app.core.diff import changes_between  # noqa: E402
from app.core.exceptions import NotFoundError  # noqa: E402
from app.core.shipment_constants import TaskAssigneeType  # noqa: E402
from app.models.orders import Requirement  # noqa: E402
from app.models.payments import Invoice  # noqa: E402
from app.models.task import Task  # noqa: E402
from app.repositories.records import MemberDirectory, TaskRecordRepository  # noqa: E402
from app.services.record_support import jsonable  # noqa: E402

RECORD_TASK_COMMAND = "tasks.add"
RECORD_TASK_TYPES: Final = frozenset({"invoice", "requirement"})
# The fields `TaskService.create` audits and names in its `task.created` event.
_RECORD_TASK_AUDITED: Final = (
    "title",
    "detail",
    "assignee_user_id",
    "due_at",
    "remind_at",
    "status",
    "priority",
)


class RecordTask(StrictModel):
    title: Annotated[str, StringConstraints(strip_whitespace=True, min_length=1, max_length=300)]
    detail: Annotated[str, StringConstraints(max_length=2000)] | None = None
    due_at: AwareDatetime | None = None
    assignee_type: Literal["human"] = "human"
    assignee_user_id: uuid.UUID | None = None


class RecordTaskArgs(StrictModel):
    subject_type: Annotated[str, StringConstraints(pattern=r"^[a-z][a-z_]{1,39}$")]
    subject_id: uuid.UUID
    task: RecordTask


async def record_task_add(call: CommandCall, args: BaseModel) -> GatewayResult:
    """Add an AI task on an invoice or a requirement at the version the turn read; a repeat with
    the same dedupe key returns the first task and writes nothing. The record's version stays."""
    assert isinstance(args, RecordTaskArgs)
    if args.subject_type not in RECORD_TASK_TYPES:
        raise CommandNotAllowedError(RECORD_TASK_COMMAND, "record_type_not_allowed")
    if call.dedupe_key is None:
        raise BadRequestError(
            copy.DESK_ERRORS["bad_command"], details={"code": "dedupe_key_required"}
        )
    # Through the tenant session: RLS hides another workspace's record (same 404). Read the row
    # afresh (the session may hold it from the turn's snapshot) and lock it: a concurrent repeat
    # of this key waits here, then finds the first task below instead of hitting
    # `uq_tasks_dedupe_key`.
    record: Invoice | Requirement | None = (
        await call.session.get(
            Invoice, args.subject_id, populate_existing=True, with_for_update=True
        )
        if args.subject_type == "invoice"
        else await call.session.get(
            Requirement, args.subject_id, populate_existing=True, with_for_update=True
        )
    )
    if record is None:
        raise NotFoundError(
            copy.DESK_ERRORS["not_found"],
            details={"code": "not_found", "subject_type": args.subject_type},
        )
    tasks = TaskRecordRepository(call.session)
    existing = await tasks.by_dedupe_key(call.dedupe_key)
    if existing is not None:
        if (existing.record_type, existing.record_id) != (args.subject_type, args.subject_id):
            # The key belongs to a task on another record: never hand that task back.
            raise CommandNotAllowedError(RECORD_TASK_COMMAND, "dedupe_key_other_record")
        return GatewayResult(
            command=RECORD_TASK_COMMAND,
            changed=False,
            subject_type=args.subject_type,
            subject_id=args.subject_id,
            ref_id=existing.id,
            version=record.version,
        )
    expected = call.versions.expected(args.subject_type, args.subject_id)
    if record.version != expected:
        raise StaleRecordError(args.subject_type, args.subject_id, expected)
    data = args.task
    if data.assignee_user_id is not None and data.assignee_user_id not in (
        await MemberDirectory(call.session).by_ids([data.assignee_user_id])
    ):
        raise BadRequestError(copy.TASKS["assignee_not_member"], details={"code": "bad_command"})
    ctx = call.ctx
    task = await tasks.add(
        Task(
            tenant_id=ctx.tenant_id,
            record_type=args.subject_type,
            record_id=args.subject_id,
            title=data.title,
            detail=data.detail,
            assignee_type=TaskAssigneeType.HUMAN.value,
            assignee_user_id=data.assignee_user_id,
            due_at=data.due_at,
            source=TaskSource.AI.value,
            dedupe_key=call.dedupe_key,
            created_by=ctx.actor_id,
            updated_by=ctx.actor_id,
        )
    )
    await tasks.refresh(task)
    snapshot = {k: jsonable(getattr(task, k)) for k in _RECORD_TASK_AUDITED}
    await AuditRepository(call.session).record(
        ctx,
        action=AuditAction.CREATE.value,
        subject_type="task",
        subject_id=task.id,
        summary=copy.RECORD_EVENT_LINES["task.created"].format(title=task.title)[:500],
        changes=changes_between({}, snapshot),
    )
    await EventRepository(call.session).append(
        ctx,
        type="task.created",
        subject_type="task",
        subject_id=task.id,
        payload={
            "task_id": str(task.id),
            "title": task.title,
            "status": task.status,
            "assignee_user_id": str(task.assignee_user_id) if task.assignee_user_id else None,
            "record_type": task.record_type,
            "record_id": str(task.record_id),
            "fields": sorted(_RECORD_TASK_AUDITED),
        },
    )
    return GatewayResult(
        command=RECORD_TASK_COMMAND,
        changed=True,
        subject_type=args.subject_type,
        subject_id=args.subject_id,
        ref_id=task.id,
        version=record.version,
    )


# --- end #673


# The shipment proposal kinds AI actors may submit (ADR 0210 §4.4). Everything else is a person's
# decision through `apply_record_change`.
SHIPMENT_COMMANDS: tuple[AICommand, ...] = (
    AICommand("shipment.task_add", TaskAddArgs, task_add),
    AICommand("shipment.task_update", TaskUpdateArgs, task_update),
    AICommand("shipment.risk_refresh", ShipmentArgs, risk_refresh),
    AICommand("shipment.requirements_refresh", ShipmentArgs, requirements_refresh),
)


def default_commands() -> AICommandRegistry:
    registry = AICommandRegistry()
    for command in SHIPMENT_COMMANDS:
        registry.register(command)
    registry.register(AICommand(HANDOFF_COMMAND, HandoffArgs, handoff))
    registry.register(AICommand(RECORD_TASK_COMMAND, RecordTaskArgs, record_task_add))  # #673
    return registry


commands = default_commands()
