"""A saved dashboard: a named set of report widgets, personal or shared with the team (ADR 0392)."""

from __future__ import annotations

import uuid
from typing import Any

from sqlalchemy import CheckConstraint, ForeignKey, Index, String, Text, text
from sqlalchemy.dialects.postgresql import JSONB
from sqlalchemy.orm import Mapped, mapped_column

from app.core.shipment_constants import SavedViewScope
from app.db.base import (
    ArchiveMixin,
    AuditMixin,
    Base,
    TenantMixin,
    TimestampMixin,
    UUIDPrimaryKeyMixin,
    VersionMixin,
    enum_check,
)


class Dashboard(
    UUIDPrimaryKeyMixin,
    TenantMixin,
    TimestampMixin,
    AuditMixin,
    ArchiveMixin,
    VersionMixin,
    Base,
):
    """`user` dashboards belong to their owner; `team` dashboards are shared with every member
    who can read trade records. At most one live team dashboard is the workspace default."""

    __tablename__ = "dashboards"
    __table_args__ = (
        enum_check("scope", SavedViewScope),
        CheckConstraint("length(trim(name)) > 0", name="name_not_blank"),
        CheckConstraint(
            "(scope = 'user') = (owner_user_id IS NOT NULL)", name="user_scope_has_owner"
        ),
        Index(
            "ux_dashboards_default",
            "tenant_id",
            unique=True,
            postgresql_where=text("is_default AND archived_at IS NULL"),
        ),
        Index("ix_dashboards_scope_owner", "tenant_id", "scope", "owner_user_id"),
    )

    name: Mapped[str] = mapped_column(String(120))
    description: Mapped[str | None] = mapped_column(Text, default=None)
    scope: Mapped[str] = mapped_column(String(8), default=SavedViewScope.USER.value)
    owner_user_id: Mapped[uuid.UUID | None] = mapped_column(
        ForeignKey("users.id", ondelete="CASCADE"), default=None
    )
    is_default: Mapped[bool] = mapped_column(default=False, server_default=text("false"))
    widgets: Mapped[list[dict[str, Any]]] = mapped_column(
        JSONB, default=list, server_default=text("'[]'::jsonb")
    )
