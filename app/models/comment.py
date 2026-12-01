"""Comments with @mentions on any record (W-08), and their edit history."""

from __future__ import annotations

import uuid
from datetime import datetime

from sqlalchemy import ForeignKey, Index, String, Text, Uuid
from sqlalchemy.dialects.postgresql import ARRAY
from sqlalchemy.orm import Mapped, mapped_column

from app.core.subjects import SubjectType
from app.db.base import (
    ArchiveMixin,
    Base,
    TenantMixin,
    TimestampMixin,
    UUIDPrimaryKeyMixin,
    VersionMixin,
    enum_check,
)


class Comment(UUIDPrimaryKeyMixin, TenantMixin, TimestampMixin, ArchiveMixin, VersionMixin, Base):
    __tablename__ = "comments"
    __table_args__ = (
        enum_check("subject_type", SubjectType),
        Index("ix_comments_subject", "tenant_id", "subject_type", "subject_id", "created_at"),
    )

    subject_type: Mapped[str] = mapped_column(String(40))
    subject_id: Mapped[uuid.UUID]
    author_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("users.id"))
    body: Mapped[str] = mapped_column(Text)
    mentioned_user_ids: Mapped[list[uuid.UUID]] = mapped_column(ARRAY(Uuid()), default=list)
    edited_at: Mapped[datetime | None] = mapped_column(default=None)


class CommentRevision(UUIDPrimaryKeyMixin, TenantMixin, TimestampMixin, Base):
    """The text a comment had before an edit (newest revision = the text just replaced)."""

    __tablename__ = "comment_revisions"
    __table_args__ = (Index("ix_comment_revisions_comment", "comment_id", "created_at"),)

    comment_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("comments.id", ondelete="CASCADE"))
    body: Mapped[str] = mapped_column(Text)
    mentioned_user_ids: Mapped[list[uuid.UUID]] = mapped_column(ARRAY(Uuid()), default=list)
    # Who replaced this text, and when (the comment's version that replaced it).
    edited_by: Mapped[uuid.UUID | None] = mapped_column(default=None)
    replaced_by_version: Mapped[int]
