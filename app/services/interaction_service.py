"""Interactions: log a call, meeting, visit or follow-up on any record (ENQ-05, INB-05)."""

from __future__ import annotations

import builtins
import uuid
from collections.abc import Sequence
from dataclasses import dataclass
from datetime import UTC, date, datetime, time, timedelta
from typing import Any

from app.core import clock, copy
from app.core.constants import AuditAction
from app.core.diff import changes_between
from app.core.exceptions import (
    BadRequestError,
    ConflictError,
    NotFoundError,
    PermissionDeniedError,
    UnprocessableError,
)
from app.core.http import ensure_version
from app.core.permissions import Permission
from app.core.record_constants import InteractionKind
from app.core.shipment_constants import OPEN_TASK_STATUSES
from app.core.subjects import SubjectType
from app.core.tenancy import TenantContext
from app.models.interaction import Interaction
from app.repositories.activity import AuditRepository, EventRepository
from app.repositories.party import ContactRepository
from app.repositories.records import InteractionFilters, InteractionRepository, MemberDirectory
from app.schemas.pagination import Page
from app.schemas.records import (
    InteractionCreate,
    InteractionRead,
    InteractionUpdate,
    TaskCreate,
    TaskUpdate,
)
from app.services.record_support import ensure_can_see_archived, jsonable
from app.services.subject_access import SubjectAccess
from app.services.task_service import TaskService

# Clocks drift and people log a meeting that starts in a minute; a week ahead is a typo.
FUTURE_SLACK = timedelta(days=1)

# --- #319 interactions
# A log is a record of what happened: its author may correct it for a week, then it is final.
EDIT_WINDOW = timedelta(days=7)
_AUDITED = (
    "occurred_at",
    "duration_minutes",
    "contact_id",
    "summary",
    "outcome",
    "next_step",
    "next_step_at",
    "archived_at",
)


@dataclass(frozen=True)
class InteractionListQuery:
    subject_type: SubjectType | None = None
    subject_id: uuid.UUID | None = None
    created_by_me: bool = False
    created_by: uuid.UUID | None = None
    kinds: Sequence[InteractionKind] = ()
    occurred_from: date | None = None
    occurred_to: date | None = None
    contact_id: uuid.UUID | None = None
    include_archived: bool = False


def _snapshot(row: Interaction) -> dict[str, Any]:
    return {k: jsonable(getattr(row, k)) for k in _AUDITED}


class InteractionService:
    def __init__(
        self,
        ctx: TenantContext,
        access: SubjectAccess,
        interactions: InteractionRepository,
        contacts: ContactRepository,
        audit: AuditRepository,
        events: EventRepository,
        tasks: TaskService,
        members: MemberDirectory,
    ) -> None:
        self._tasks = tasks
        self._members = members
        self._ctx = ctx
        self._access = access
        self._interactions = interactions
        self._contacts = contacts
        self._audit = audit
        self._events = events

    async def list(
        self, query: InteractionListQuery, *, cursor: str | None, limit: int | None
    ) -> Page[InteractionRead]:
        ensure_can_see_archived(self._access.permissions, query.include_archived)
        subject_types: list[str] | None = None
        if query.subject_type is not None and query.subject_id is not None:
            await self._access.require(query.subject_type, query.subject_id)
        elif query.subject_type is not None:
            self._access.require_kind(query.subject_type)
        else:
            # Across records: only the kinds of record this role may read.
            subject_types = [t.value for t in self._access.readable()]
        author = query.created_by
        if query.created_by_me:
            author = self._ctx.actor_id
            if author is None:
                return Page(items=[], next_cursor=None)
        rows, next_cursor = await self._interactions.search(
            InteractionFilters(
                subject_type=query.subject_type.value if query.subject_type else None,
                subject_id=query.subject_id,
                subject_types=subject_types,
                created_by=author,
                kinds=[k.value for k in query.kinds],
                occurred_from=_start_of(query.occurred_from),
                occurred_before=_start_of(query.occurred_to, plus_days=1),
                contact_id=query.contact_id,
                include_archived=query.include_archived,
            ),
            cursor=cursor,
            limit=limit,
        )
        return Page(items=await self._reads(rows), next_cursor=next_cursor)

    async def get(self, interaction_id: uuid.UUID) -> InteractionRead:
        row = await self._require(interaction_id)
        await self._access.require(SubjectType(row.subject_type), row.subject_id)
        return (await self._reads([row]))[0]

    async def log(self, data: InteractionCreate) -> InteractionRead:
        await self._access.require(data.subject_type, data.subject_id, write=True)
        if data.create_task and data.next_step_at is None:
            raise UnprocessableError(
                copy.INTERACTIONS["next_step_at_required"],
                details={"code": "next_step_at_required"},
            )
        await self._check_when_and_who(data.occurred_at, data.contact_id)
        kind_label = copy.INTERACTION_KIND_LABELS.get(data.kind.value, data.kind.value)
        task_id: uuid.UUID | None = None
        if data.create_task and data.next_step_at is not None:
            # Through the task service, so a shipment's task goes through its coordinator.
            task = await self._tasks.create(
                TaskCreate(
                    subject_type=data.subject_type,
                    subject_id=data.subject_id,
                    title=data.next_step
                    or copy.INTERACTIONS["follow_up_title"].format(kind_label=kind_label),
                    assignee_user_id=self._ctx.actor_id,
                    due_at=data.next_step_at,
                )
            )
            task_id = task.id
        row = await self._interactions.add(
            Interaction(
                tenant_id=self._ctx.tenant_id,
                created_by=self._ctx.actor_id,
                updated_by=self._ctx.actor_id,
                task_id=task_id,
                **{
                    **data.model_dump(exclude={"create_task"}),
                    "subject_type": data.subject_type.value,
                    "kind": data.kind.value,
                    "direction": data.direction.value,
                },
            )
        )
        await self._interactions.refresh(row)
        read = (await self._reads([row]))[0]
        await self._audit.record(
            self._ctx,
            action=AuditAction.CREATE,
            subject_type=row.subject_type,
            subject_id=row.subject_id,
            summary=copy.RECORD_EVENT_LINES["interaction.logged"].format(
                kind_label=read.kind_label
            ),
            changes={"interaction": {"from": None, "to": str(row.id)}},
        )
        await self._events.append(
            self._ctx,
            type="interaction.logged",
            subject_type=row.subject_type,
            subject_id=row.subject_id,
            payload={
                "interaction_id": str(row.id),
                "kind": row.kind,
                "kind_label": read.kind_label,
                "occurred_at": row.occurred_at.isoformat(),
                "task_id": str(task_id) if task_id else None,
            },
        )
        return read

    # --- #319 interactions: edit and archive

    async def update(
        self, interaction_id: uuid.UUID, data: InteractionUpdate, *, expected_version: int
    ) -> InteractionRead:
        row = await self._require(interaction_id, lock=True)
        await self._access.require(SubjectType(row.subject_type), row.subject_id, write=True)
        # Who and when first (403/409), then the version (412): repeating a refused edit with the
        # old ETag must still say why it was refused.
        if row.created_by != self._ctx.actor_id:
            raise PermissionDeniedError(
                copy.INTERACTIONS["not_author"], details={"code": "interaction_not_author"}
            )
        self._ensure_live(row)
        if clock.now() - row.created_at > EDIT_WINDOW:
            raise ConflictError(
                copy.INTERACTIONS["edit_window_closed"].format(days=EDIT_WINDOW.days),
                details={"code": "interaction_edit_window_closed"},
            )
        ensure_version(expected_version, row.version)
        values = data.model_dump(exclude_unset=True)
        await self._check_when_and_who(values.get("occurred_at"), values.get("contact_id"))
        before = _snapshot(row)
        for key, value in values.items():
            setattr(row, key, value)
        diff = changes_between(before, _snapshot(row))
        if not diff:
            return (await self._reads([row]))[0]
        row.version += 1
        row.updated_by = self._ctx.actor_id
        await self._interactions.flush()
        if "next_step_at" in diff and row.next_step_at is not None:
            await self._move_task(row)
        read = (await self._reads([row], refresh=True))[0]
        await self._record("interaction.updated", row, read.kind_label, AuditAction.UPDATE, diff)
        return read

    async def archive(self, interaction_id: uuid.UUID, *, expected_version: int) -> None:
        row = await self._require(interaction_id, lock=True)
        await self._access.require(SubjectType(row.subject_type), row.subject_id)
        if (
            row.created_by != self._ctx.actor_id
            and Permission.SETTINGS_MANAGE not in self._access.permissions
        ):
            raise PermissionDeniedError(
                copy.INTERACTIONS["archive_not_allowed"],
                details={"code": "interaction_not_author"},
            )
        self._ensure_live(row)
        ensure_version(expected_version, row.version)
        row.archived_at = clock.now()
        row.version += 1
        row.updated_by = self._ctx.actor_id
        await self._interactions.flush()
        # The follow-up task is its own piece of work: it stays.
        kind_label = copy.INTERACTION_KIND_LABELS.get(row.kind, row.kind)
        await self._record(
            "interaction.archived",
            row,
            kind_label,
            AuditAction.ARCHIVE,
            {"archived_at": {"from": None, "to": jsonable(row.archived_at)}},
        )

    # ---------------------------------------------------------------- helpers

    async def _require(self, interaction_id: uuid.UUID, *, lock: bool = False) -> Interaction:
        """The interaction, archived or not (an archived one stays readable by id)."""
        row = await (
            self._interactions.get_locked(interaction_id)
            if lock
            else self._interactions.get(interaction_id)
        )
        if row is None:
            raise NotFoundError(
                copy.INTERACTIONS["not_found"], context={"interaction_id": str(interaction_id)}
            )
        return row

    @staticmethod
    def _ensure_live(row: Interaction) -> None:
        if row.archived_at is not None:
            raise ConflictError(
                copy.INTERACTIONS["archived"], details={"code": "interaction_archived"}
            )

    async def _check_when_and_who(
        self, occurred_at: datetime | None, contact_id: uuid.UUID | None
    ) -> None:
        if occurred_at is not None and occurred_at > clock.now() + FUTURE_SLACK:
            raise BadRequestError(copy.INTERACTIONS["future"])
        if contact_id is not None:
            contact = await self._contacts.get(contact_id)
            if contact is None or contact.archived_at is not None:
                raise BadRequestError(copy.INTERACTIONS["contact_not_found"])

    async def _move_task(self, row: Interaction) -> None:
        """The follow-up task's due date follows `next_step_at` (while the task is still open)."""
        if row.task_id is None:
            return
        task = await self._tasks.get(row.task_id)
        if task.archived_at is not None or task.status not in OPEN_TASK_STATUSES:
            return
        # The task's own version is read under this edit's lock, so a 412 here would only come
        # from a concurrent task edit (it names the task, not the log): the caller retries.
        await self._tasks.update(
            task.id, TaskUpdate(due_at=row.next_step_at), expected_version=task.version
        )

    async def _record(
        self,
        type_: str,
        row: Interaction,
        kind_label: str,
        action: AuditAction,
        changes: dict[str, Any],
    ) -> None:
        await self._audit.record(
            self._ctx,
            action=action,
            subject_type=row.subject_type,
            subject_id=row.subject_id,
            summary=copy.RECORD_EVENT_LINES[type_].format(kind_label=kind_label),
            changes=changes,
        )
        await self._events.append(
            self._ctx,
            type=type_,
            subject_type=row.subject_type,
            subject_id=row.subject_id,
            payload={
                "interaction_id": str(row.id),
                "kind": row.kind,
                "kind_label": kind_label,
                "fields": sorted(changes),
            },
        )

    async def _reads(
        self, rows: Sequence[Interaction], *, refresh: bool = False
    ) -> builtins.list[InteractionRead]:
        if refresh:
            for r in rows:
                await self._interactions.refresh(r)
        authors = await self._members.by_ids(
            list({r.created_by for r in rows if r.created_by is not None})
        )
        out: list[InteractionRead] = []
        for r in rows:
            read = InteractionRead.model_validate(r)
            member = authors.get(r.created_by) if r.created_by is not None else None
            read.created_by_name = member.full_name if member is not None else None
            out.append(read)
        return out


def _start_of(day: date | None, *, plus_days: int = 0) -> datetime | None:
    if day is None:
        return None
    return datetime.combine(day + timedelta(days=plus_days), time.min, tzinfo=UTC)
