"""Comments with @mentions on any record (W-08, ADR 0075).

Only active members of the workspace can be mentioned. Each edit keeps the replaced text as a
revision (edit history). Mentions added by a create or an edit go out as `mention` notifications
(produced from the `comment.created` / `comment.updated` events). Comments are archived, never
deleted; audit entries never carry comment text (`body` is a masked field).
"""

from __future__ import annotations

import builtins
import uuid
from collections.abc import Sequence

from app.core import clock, copy
from app.core.constants import AuditAction
from app.core.exceptions import BadRequestError, NotFoundError, PermissionDeniedError
from app.core.http import ensure_version
from app.core.permissions import Permission
from app.core.subjects import SubjectType
from app.core.tenancy import TenantContext
from app.models.comment import Comment, CommentRevision
from app.repositories.activity import AuditRepository, EventRepository
from app.repositories.records import CommentRepository, MemberDirectory
from app.schemas.pagination import Page
from app.schemas.records import CommentCreate, CommentRead, CommentRevisionRead, CommentUpdate
from app.services.subject_access import SubjectAccess

SUBJECT = "comment"
EXCERPT_CHARS = 140


def _unique(ids: Sequence[uuid.UUID]) -> list[uuid.UUID]:
    return list(dict.fromkeys(ids))


def excerpt(body: str) -> str:
    flat = " ".join(body.split())
    return flat if len(flat) <= EXCERPT_CHARS else flat[: EXCERPT_CHARS - 1] + "…"


class CommentService:
    def __init__(
        self,
        ctx: TenantContext,
        access: SubjectAccess,
        comments: CommentRepository,
        members: MemberDirectory,
        audit: AuditRepository,
        events: EventRepository,
    ) -> None:
        self._ctx = ctx
        self._access = access
        self._comments = comments
        self._members = members
        self._audit = audit
        self._events = events

    async def list(
        self,
        subject_type: SubjectType,
        subject_id: uuid.UUID,
        *,
        cursor: str | None,
        limit: int | None,
    ) -> Page[CommentRead]:
        await self._access.require(subject_type, subject_id)
        rows, next_cursor = await self._comments.for_subject(
            subject_type.value, subject_id, cursor=cursor, limit=limit
        )
        return Page(items=[CommentRead.model_validate(c) for c in rows], next_cursor=next_cursor)

    async def create(self, data: CommentCreate) -> CommentRead:
        await self._access.require(data.subject_type, data.subject_id, write=True)
        mentions = await self._mentions(data.mentioned_user_ids)
        comment = await self._comments.add(
            Comment(
                tenant_id=self._ctx.tenant_id,
                subject_type=data.subject_type.value,
                subject_id=data.subject_id,
                author_id=self._require_actor(),
                body=data.body,
                mentioned_user_ids=mentions,
            )
        )
        await self._audit.record(
            self._ctx,
            action=AuditAction.CREATE,
            subject_type=data.subject_type.value,
            subject_id=data.subject_id,
            summary=copy.RECORD_EVENT_LINES["comment.created"],
            changes={"comment": {"from": None, "to": str(comment.id)}},
        )
        await self._event("comment.created", comment, new_mentions=mentions)
        return CommentRead.model_validate(comment)

    async def update(
        self, comment_id: uuid.UUID, data: CommentUpdate, *, expected_version: int
    ) -> CommentRead:
        comment = await self._require(comment_id, lock=True)
        # Access (403/404/409) before the version (412), so nothing leaks to who can't see it.
        await self._access.require(
            SubjectType(comment.subject_type), comment.subject_id, write=True
        )
        if comment.author_id != self._ctx.actor_id:
            raise PermissionDeniedError(copy.COMMENTS["not_author"])
        ensure_version(expected_version, comment.version)
        mentions = await self._mentions(data.mentioned_user_ids)
        if data.body == comment.body and mentions == list(comment.mentioned_user_ids):
            return CommentRead.model_validate(comment)
        await self._comments.add_revision(
            CommentRevision(
                tenant_id=self._ctx.tenant_id,
                comment_id=comment.id,
                body=comment.body,
                mentioned_user_ids=list(comment.mentioned_user_ids),
                edited_by=self._ctx.actor_id,
                replaced_by_version=comment.version + 1,
            )
        )
        added = [m for m in mentions if m not in set(comment.mentioned_user_ids)]
        comment.body = data.body
        comment.mentioned_user_ids = mentions
        comment.edited_at = clock.now()
        comment.version += 1
        await self._comments.flush()
        await self._comments.refresh(comment)
        await self._audit.record(
            self._ctx,
            action=AuditAction.UPDATE,
            subject_type=comment.subject_type,
            subject_id=comment.subject_id,
            summary=copy.RECORD_EVENT_LINES["comment.updated"],
            # Comment text never goes into the audit log (masked as "changed").
            changes={"body": {"changed": True}},
        )
        await self._event("comment.updated", comment, new_mentions=added)
        return CommentRead.model_validate(comment)

    async def archive(self, comment_id: uuid.UUID, *, expected_version: int) -> None:
        comment = await self._require(comment_id, lock=True)
        await self._access.require(
            SubjectType(comment.subject_type), comment.subject_id, write=True
        )
        if (
            comment.author_id != self._ctx.actor_id
            and Permission.RECORDS_ARCHIVED not in self._access.permissions
        ):
            raise PermissionDeniedError(copy.COMMENTS["cannot_remove"])
        ensure_version(expected_version, comment.version)
        comment.archived_at = clock.now()
        comment.version += 1
        await self._comments.flush()
        await self._audit.record(
            self._ctx,
            action=AuditAction.ARCHIVE,
            subject_type=comment.subject_type,
            subject_id=comment.subject_id,
            summary=copy.RECORD_EVENT_LINES["comment.archived"],
            changes={"comment": {"from": str(comment.id), "to": None}},
        )
        await self._event("comment.archived", comment, new_mentions=[])

    async def revisions(self, comment_id: uuid.UUID) -> builtins.list[CommentRevisionRead]:
        comment = await self._require(comment_id)
        await self._access.require(SubjectType(comment.subject_type), comment.subject_id)
        return [
            CommentRevisionRead.model_validate(r)
            for r in await self._comments.revisions(comment.id)
        ]

    # ---------------------------------------------------------------- helpers

    async def _require(self, comment_id: uuid.UUID, *, lock: bool = False) -> Comment:
        comment = await self._comments.get_live(comment_id, lock=lock)
        if comment is None:
            raise NotFoundError(copy.COMMENTS["not_found"], context={"comment_id": str(comment_id)})
        return comment

    def _require_actor(self) -> uuid.UUID:
        if self._ctx.actor_id is None:  # pragma: no cover - comments come from people
            raise PermissionDeniedError(copy.RECORDS["no_access"])
        return self._ctx.actor_id

    async def _mentions(self, user_ids: Sequence[uuid.UUID]) -> builtins.list[uuid.UUID]:
        wanted = _unique(user_ids)
        found = await self._members.by_ids(wanted)
        if len(found) != len(wanted):
            raise BadRequestError(
                copy.COMMENTS["mention_not_member"],
                details={"code": "mention_not_member"},
            )
        return wanted

    async def _event(
        self, type_: str, comment: Comment, *, new_mentions: Sequence[uuid.UUID]
    ) -> None:
        await self._events.append(
            self._ctx,
            type=type_,
            subject_type=comment.subject_type,
            subject_id=comment.subject_id,
            payload={
                "comment_id": str(comment.id),
                # Ids only: the text stays on the comment (the activity feed is workspace-wide).
                "new_mentions": [str(m) for m in new_mentions if m != self._ctx.actor_id],
            },
        )
