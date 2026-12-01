"""Skills: procedural memory, versioned and gated by an eval suite (BUILD_PROMPT §11.1, §11.3,
ADR 0062).

A skill version is a prompt template (written by people), a tool allow-list (a subset of Purser's
tools), examples and the id of the eval suite it must pass. Only a version that passed its suite
(against its exact content hash) can become active; activating another version retires the current
one, and rolling back re-activates an earlier version that passed.
"""

from __future__ import annotations

import uuid
from datetime import datetime
from typing import Any

from sqlalchemy import CheckConstraint, ForeignKey, Integer, String, Text, UniqueConstraint
from sqlalchemy.dialects.postgresql import ARRAY, JSONB
from sqlalchemy.orm import Mapped, mapped_column

from app.core.purser_constants import SkillEvalStatus, SkillStatus
from app.db.base import (
    AuditMixin,
    Base,
    TenantMixin,
    TimestampMixin,
    UUIDPrimaryKeyMixin,
    VersionMixin,
    enum_check,
)


class Skill(UUIDPrimaryKeyMixin, TenantMixin, TimestampMixin, AuditMixin, VersionMixin, Base):
    __tablename__ = "skills"
    __table_args__ = (UniqueConstraint("tenant_id", "name"),)

    name: Mapped[str] = mapped_column(String(80))
    description: Mapped[str] = mapped_column(Text)
    active_version_id: Mapped[uuid.UUID | None] = mapped_column(default=None)


class SkillVersion(UUIDPrimaryKeyMixin, TenantMixin, TimestampMixin, AuditMixin, Base):
    __tablename__ = "skill_versions"
    __table_args__ = (
        UniqueConstraint("skill_id", "version_no"),
        enum_check("status", SkillStatus),
        enum_check("eval_status", SkillEvalStatus),
        # Defence in depth: an active version passed its eval suite.
        CheckConstraint("status <> 'active' OR eval_status = 'passed'", name="active_passed"),
    )

    skill_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("skills.id", ondelete="CASCADE"))
    version_no: Mapped[int] = mapped_column(Integer)
    prompt_template: Mapped[str] = mapped_column(Text)
    tool_allowlist: Mapped[list[str]] = mapped_column(ARRAY(String(48)), default=list)
    examples: Mapped[list[dict[str, Any]]] = mapped_column(JSONB, default=list)
    eval_suite_id: Mapped[str] = mapped_column(String(80))
    content_hash: Mapped[str] = mapped_column(String(64))
    status: Mapped[str] = mapped_column(String(16), default=SkillStatus.DRAFT)
    eval_status: Mapped[str] = mapped_column(String(16), default=SkillEvalStatus.NOT_RUN)
    # {"suite", "content_hash", "passed", "cases": [{"name", "passed", "detail"}], "score"}
    eval_result: Mapped[dict[str, Any] | None] = mapped_column(JSONB, default=None)
    evaluated_at: Mapped[datetime | None] = mapped_column(default=None)
    activated_at: Mapped[datetime | None] = mapped_column(default=None)
    activated_by: Mapped[uuid.UUID | None] = mapped_column(default=None)
