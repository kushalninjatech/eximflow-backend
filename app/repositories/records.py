"""Data access for the shared record sub-resources: tasks (generic view), checklist items, comments
and their revisions, file links, interactions and the members they mention or notify (ADR 0075).

Every query runs in the caller's tenant transaction (RLS); nothing here takes a tenant id.
"""

from __future__ import annotations

import builtins
import uuid
from collections import defaultdict
from collections.abc import Sequence
from dataclasses import dataclass
from datetime import UTC, datetime

from sqlalchemy import ColumnElement, Select, and_, func, literal, or_, select, tuple_, update
from sqlalchemy.ext.asyncio import AsyncSession

from app.core import copy
from app.core.access_policy import AccessPolicy, member_policy
from app.core.constants import MembershipStatus, Role
from app.core.exceptions import BadRequestError
from app.core.pagination import clamp_limit, decode_cursor, encode_cursor
from app.core.permissions import Permission
from app.core.shipment_constants import OPEN_TASK_STATUSES
from app.core.subjects import SubjectType
from app.models.comment import Comment, CommentRevision
from app.models.document import Document
from app.models.file_link import FileLink
from app.models.interaction import Interaction
from app.models.membership import Membership
from app.models.platform_access import CustomRole
from app.models.task import Task, TaskChecklistItem
from app.models.user import User
from app.repositories.base import BaseRepository, _check_cursor_types
from app.repositories.cost_documents import cost_bearing

# Tasks without a due date sort after every dated one (keyset needs a non-null key).
NO_DUE = datetime(9999, 12, 31, tzinfo=UTC)


@dataclass(frozen=True)
class TaskFilters:
    assignee_id: uuid.UUID | None = None
    unassigned: bool = False
    statuses: Sequence[str] = ()
    open_only: bool = False
    due_before: datetime | None = None
    record_type: str | None = None
    record_id: uuid.UUID | None = None
    # Only tasks on these kinds of record (what the caller's role may read).
    record_types: Sequence[str] | None = None
    include_archived: bool = False


class TaskRecordRepository(BaseRepository[Task]):
    """Tasks on any record. Shipment tasks are written by the shipment coordinator; this
    repository reads them all and writes the task-only fields (priority, reminder, checklist)."""

    model = Task

    async def get_live(self, task_id: uuid.UUID, *, lock: bool = False) -> Task | None:
        stmt = select(Task).where(Task.id == task_id, Task.archived_at.is_(None))
        if lock:
            stmt = stmt.with_for_update()
        return (await self.db.execute(stmt)).scalar_one_or_none()

    async def get_any(self, task_id: uuid.UUID, *, lock: bool = False) -> Task | None:
        stmt = select(Task).where(Task.id == task_id)
        if lock:
            stmt = stmt.with_for_update()
        return (await self.db.execute(stmt)).scalar_one_or_none()

    async def search(
        self, filters: TaskFilters, *, cursor: str | None, limit: int | None
    ) -> tuple[builtins.list[Task], str | None]:
        stmt = select(Task)
        if not filters.include_archived:
            stmt = stmt.where(Task.archived_at.is_(None))
        if filters.assignee_id is not None:
            stmt = stmt.where(Task.assignee_user_id == filters.assignee_id)
        if filters.unassigned:
            stmt = stmt.where(Task.assignee_user_id.is_(None))
        if filters.statuses:
            stmt = stmt.where(Task.status.in_(list(filters.statuses)))
        if filters.open_only:
            stmt = stmt.where(Task.status.in_([s.value for s in OPEN_TASK_STATUSES]))
        if filters.due_before is not None:
            stmt = stmt.where(Task.due_at < filters.due_before)
        if filters.record_type is not None:
            stmt = stmt.where(Task.record_type == filters.record_type)
        if filters.record_id is not None:
            stmt = stmt.where(Task.record_id == filters.record_id)
        if filters.record_types is not None:
            stmt = stmt.where(Task.record_type.in_(list(filters.record_types)))
        due = func.coalesce(Task.due_at, literal(NO_DUE))
        size = clamp_limit(limit)
        if cursor is not None:
            after = decode_cursor(cursor, arity=2)
            if not isinstance(after[0], datetime) or not isinstance(after[1], uuid.UUID):
                raise BadRequestError(copy.REFERENCE["bad_cursor"])
            stmt = stmt.where(tuple_(due, Task.id) > tuple_(literal(after[0]), literal(after[1])))
        rows = list((await self.db.execute(stmt.order_by(due, Task.id).limit(size + 1))).scalars())
        if len(rows) <= size:
            return rows, None
        rows = rows[:size]
        last = rows[-1]
        return rows, encode_cursor((last.due_at or NO_DUE, last.id))

    # --- #17 nav counts
    async def count(self, filters: TaskFilters) -> int:
        """How many tasks `search(filters)` would list in total. The filters repeat the ones in
        `search`: keep them in step."""
        stmt = select(func.count(Task.id))
        if not filters.include_archived:
            stmt = stmt.where(Task.archived_at.is_(None))
        if filters.assignee_id is not None:
            stmt = stmt.where(Task.assignee_user_id == filters.assignee_id)
        if filters.unassigned:
            stmt = stmt.where(Task.assignee_user_id.is_(None))
        if filters.statuses:
            stmt = stmt.where(Task.status.in_(list(filters.statuses)))
        if filters.open_only:
            stmt = stmt.where(Task.status.in_([s.value for s in OPEN_TASK_STATUSES]))
        if filters.due_before is not None:
            stmt = stmt.where(Task.due_at < filters.due_before)
        if filters.record_type is not None:
            stmt = stmt.where(Task.record_type == filters.record_type)
        if filters.record_id is not None:
            stmt = stmt.where(Task.record_id == filters.record_id)
        if filters.record_types is not None:
            stmt = stmt.where(Task.record_type.in_(list(filters.record_types)))
        return int((await self.db.execute(stmt)).scalar_one())

    async def by_dedupe_key(self, key: str) -> Task | None:
        stmt = select(Task).where(Task.dedupe_key == key)
        return (await self.db.execute(stmt)).scalar_one_or_none()

    # ---------------------------------------------------------------- checklist

    async def checklists(
        self, task_ids: Sequence[uuid.UUID]
    ) -> dict[uuid.UUID, builtins.list[TaskChecklistItem]]:
        out: dict[uuid.UUID, list[TaskChecklistItem]] = defaultdict(list)
        if not task_ids:
            return out
        stmt = (
            select(TaskChecklistItem)
            .where(TaskChecklistItem.task_id.in_(list(task_ids)))
            .order_by(TaskChecklistItem.task_id, TaskChecklistItem.position, TaskChecklistItem.id)
        )
        for item in (await self.db.execute(stmt)).scalars():
            out[item.task_id].append(item)
        return out

    async def checklist_item(
        self, task_id: uuid.UUID, item_id: uuid.UUID
    ) -> TaskChecklistItem | None:
        stmt = select(TaskChecklistItem).where(
            TaskChecklistItem.id == item_id, TaskChecklistItem.task_id == task_id
        )
        return (await self.db.execute(stmt)).scalar_one_or_none()

    async def add_item(self, item: TaskChecklistItem) -> TaskChecklistItem:
        self.db.add(item)
        await self.db.flush()
        return item

    async def remove_item(self, item: TaskChecklistItem) -> None:
        """Checklist lines are part of their task (like a shipment's lines), not records."""
        await self.db.delete(item)
        await self.db.flush()

    async def count_items(self, task_id: uuid.UUID) -> int:
        stmt = (
            select(func.count())
            .select_from(TaskChecklistItem)
            .where(TaskChecklistItem.task_id == task_id)
        )
        return int((await self.db.execute(stmt)).scalar_one())

    async def next_position(self, task_id: uuid.UUID) -> int:
        stmt = select(func.coalesce(func.max(TaskChecklistItem.position), 0)).where(
            TaskChecklistItem.task_id == task_id
        )
        return int((await self.db.execute(stmt)).scalar_one()) + 1


class CommentRepository(BaseRepository[Comment]):
    model = Comment

    async def get_live(self, comment_id: uuid.UUID, *, lock: bool = False) -> Comment | None:
        stmt = select(Comment).where(Comment.id == comment_id, Comment.archived_at.is_(None))
        if lock:
            stmt = stmt.with_for_update()
        return (await self.db.execute(stmt)).scalar_one_or_none()

    async def for_subject(
        self,
        subject_type: str,
        subject_id: uuid.UUID,
        *,
        cursor: str | None,
        limit: int | None,
    ) -> tuple[builtins.list[Comment], str | None]:
        stmt = select(Comment).where(
            Comment.subject_type == subject_type,
            Comment.subject_id == subject_id,
            Comment.archived_at.is_(None),
        )
        return await self.page(
            stmt, sort=[Comment.created_at, Comment.id], cursor=cursor, limit=limit
        )

    async def add_revision(self, revision: CommentRevision) -> None:
        self.db.add(revision)
        await self.db.flush()

    async def revisions(self, comment_id: uuid.UUID) -> builtins.list[CommentRevision]:
        stmt = (
            select(CommentRevision)
            .where(CommentRevision.comment_id == comment_id)
            .order_by(CommentRevision.replaced_by_version.desc(), CommentRevision.id)
        )
        return list((await self.db.execute(stmt)).scalars())


@dataclass(frozen=True)
class FileRow:
    document: Document
    link: FileLink | None


# Documents carry these subjects as their own columns (ADR 0040): those are links too.
_DOCUMENT_COLUMNS = {
    SubjectType.SHIPMENT.value: Document.shipment_id,
    SubjectType.SALES_ORDER.value: Document.sales_order_id,
    SubjectType.PURCHASE_ORDER.value: Document.purchase_order_id,
    SubjectType.QUOTATION.value: Document.quotation_id,
}


class FileLinkRepository(BaseRepository[FileLink]):
    model = FileLink

    async def get_live(self, link_id: uuid.UUID, *, lock: bool = False) -> FileLink | None:
        stmt = select(FileLink).where(FileLink.id == link_id, FileLink.archived_at.is_(None))
        if lock:
            stmt = stmt.with_for_update()
        return (await self.db.execute(stmt)).scalar_one_or_none()

    async def find_live(
        self, document_id: uuid.UUID, subject_type: str, subject_id: uuid.UUID
    ) -> FileLink | None:
        stmt = select(FileLink).where(
            FileLink.document_id == document_id,
            FileLink.subject_type == subject_type,
            FileLink.subject_id == subject_id,
            FileLink.archived_at.is_(None),
        )
        return (await self.db.execute(stmt)).scalar_one_or_none()

    async def files_for(
        self,
        subject_type: str,
        subject_id: uuid.UUID,
        *,
        cursor: str | None,
        limit: int | None,
        hide_cost: bool = False,
    ) -> tuple[builtins.list[FileRow], str | None]:
        """Documents linked to the subject, newest first: explicit links, plus the documents whose
        own subject column names it (current versions only)."""
        link_on = and_(
            FileLink.document_id == Document.id,
            FileLink.subject_type == subject_type,
            FileLink.subject_id == subject_id,
            FileLink.archived_at.is_(None),
        )
        linked: list[ColumnElement[bool]] = [FileLink.id.is_not(None)]
        column = _DOCUMENT_COLUMNS.get(subject_type)
        if column is not None:
            linked.append(and_(column == subject_id, Document.is_current.is_(True)))
        stmt: Select[Document, FileLink] = (
            select(Document, FileLink).outerjoin(FileLink, link_on).where(or_(*linked))
        )
        if hide_cost:
            # Supplier-cost documents stay out for roles that may not see costs (ADR 0025).
            stmt = stmt.where(~cost_bearing())
        size = clamp_limit(limit)
        if cursor is not None:
            after = decode_cursor(cursor, arity=2)
            _check_cursor_types(after, [Document.created_at, Document.id])
            stmt = stmt.where(tuple_(Document.created_at, Document.id) < tuple_(*after))
        stmt = stmt.order_by(Document.created_at.desc(), Document.id.desc()).limit(size + 1)
        rows = [FileRow(d, link) for d, link in (await self.db.execute(stmt)).all()]
        if len(rows) <= size:
            return rows, None
        rows = rows[:size]
        last = rows[-1].document
        return rows, encode_cursor((last.created_at, last.id))


# --- #319 interactions
@dataclass(frozen=True)
class InteractionFilters:
    subject_type: str | None = None
    subject_id: uuid.UUID | None = None
    # The subject types the caller may read (None: a single record was asked for).
    subject_types: Sequence[str] | None = None
    created_by: uuid.UUID | None = None
    kinds: Sequence[str] = ()
    occurred_from: datetime | None = None
    occurred_before: datetime | None = None
    contact_id: uuid.UUID | None = None
    include_archived: bool = False


class InteractionRepository(BaseRepository[Interaction]):
    model = Interaction

    async def for_subject(
        self,
        subject_type: str,
        subject_id: uuid.UUID,
        *,
        cursor: str | None,
        limit: int | None,
    ) -> tuple[builtins.list[Interaction], str | None]:
        stmt = select(Interaction).where(
            Interaction.subject_type == subject_type, Interaction.subject_id == subject_id
        )
        return await self.page(
            stmt,
            sort=[Interaction.occurred_at, Interaction.id],
            cursor=cursor,
            limit=limit,
            descending=True,
        )

    # --- #319 interactions
    async def search(
        self,
        filters: InteractionFilters,
        *,
        cursor: str | None,
        limit: int | None,
    ) -> tuple[builtins.list[Interaction], str | None]:
        """Interactions newest first; archived ones only with `include_archived`."""
        stmt = select(Interaction)
        if not filters.include_archived:
            stmt = stmt.where(Interaction.archived_at.is_(None))
        if filters.subject_type is not None:
            stmt = stmt.where(Interaction.subject_type == filters.subject_type)
        if filters.subject_id is not None:
            stmt = stmt.where(Interaction.subject_id == filters.subject_id)
        if filters.subject_types is not None:
            stmt = stmt.where(Interaction.subject_type.in_(filters.subject_types))
        if filters.created_by is not None:
            stmt = stmt.where(Interaction.created_by == filters.created_by)
        if filters.kinds:
            stmt = stmt.where(Interaction.kind.in_(filters.kinds))
        if filters.occurred_from is not None:
            stmt = stmt.where(Interaction.occurred_at >= filters.occurred_from)
        if filters.occurred_before is not None:
            stmt = stmt.where(Interaction.occurred_at < filters.occurred_before)
        if filters.contact_id is not None:
            stmt = stmt.where(Interaction.contact_id == filters.contact_id)
        return await self.page(
            stmt,
            sort=[Interaction.occurred_at, Interaction.id],
            cursor=cursor,
            limit=limit,
            descending=True,
        )

    async def get_locked(self, interaction_id: uuid.UUID) -> Interaction | None:
        return await self.get_for_update(interaction_id)


@dataclass(frozen=True)
class Member:
    user_id: uuid.UUID
    role: Role
    email: str
    full_name: str
    timezone: str | None
    # The member's access: their custom role's when one is assigned (ADR 0145), else the fixed
    # role's. None (direct construction) means the fixed role's.
    access: AccessPolicy | None = None
    # --- #338 languages: the profile language notifications for this member are written in.
    language: str | None = None

    @property
    def policy(self) -> AccessPolicy:
        return self.access if self.access is not None else AccessPolicy.for_role(self.role)

    @property
    def permissions(self) -> frozenset[Permission]:
        return self.policy.permissions


class MemberDirectory:
    """Active members of the caller's workspace (memberships are RLS-scoped; users are global, so
    every query starts from memberships)."""

    def __init__(self, db: AsyncSession) -> None:
        self.db = db

    def _base(self) -> Select[Membership, User, CustomRole]:
        return (
            select(Membership, User, CustomRole)
            .join(User, User.id == Membership.user_id)
            .outerjoin(CustomRole, CustomRole.id == Membership.custom_role_id)
            .where(Membership.status == MembershipStatus.ACTIVE.value, User.is_active.is_(True))
        )

    @staticmethod
    def _member(m: Membership, u: User, custom: CustomRole | None) -> Member:
        role = Role(m.role)
        live = custom if custom is not None and custom.archived_at is None else None
        access = member_policy(
            role,
            (live.permissions, live.hidden_fields) if live is not None else None,
            custom_assigned=m.custom_role_id is not None,
        )
        return Member(u.id, role, u.email, u.full_name, u.timezone, access, u.locale)

    async def by_ids(self, user_ids: Sequence[uuid.UUID]) -> dict[uuid.UUID, Member]:
        if not user_ids:
            return {}
        stmt = self._base().where(Membership.user_id.in_(list(user_ids)))
        return {u.id: self._member(m, u, c) for m, u, c in (await self.db.execute(stmt)).all()}

    async def with_roles(self, roles: Sequence[Role]) -> builtins.list[Member]:
        if not roles:
            return []
        stmt = self._base().where(Membership.role.in_([r.value for r in roles])).order_by(User.id)
        return [self._member(m, u, c) for m, u, c in (await self.db.execute(stmt)).all()]

    async def with_permission(self, permission: Permission) -> builtins.list[Member]:
        """Active members whose access (fixed or custom role) grants `permission`."""
        stmt = self._base().order_by(User.id)
        members = [self._member(m, u, c) for m, u, c in (await self.db.execute(stmt)).all()]
        return [m for m in members if permission in m.permissions]


async def bump_versions(db: AsyncSession, task_ids: Sequence[uuid.UUID]) -> None:
    """Coordinator writes to a shipment task don't touch the task's own version; the generic API
    bumps it after them so ETags stay honest."""
    if task_ids:
        await db.execute(
            update(Task).where(Task.id.in_(list(task_ids))).values(version=Task.version + 1)
        )
