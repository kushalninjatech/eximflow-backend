"""Per-user view preferences (layout, grouping, filters per page) and saved views."""

from __future__ import annotations

import uuid
from typing import Any

from sqlalchemy import CheckConstraint, ForeignKey, Index, String, text
from sqlalchemy.dialects.postgresql import JSONB
from sqlalchemy.orm import Mapped, mapped_column

from app.core.shipment_constants import SavedViewScope, ViewLayout, ViewPage
from app.db.base import (
    ArchiveMixin,
    Base,
    TenantMixin,
    TimestampMixin,
    UUIDPrimaryKeyMixin,
    VersionMixin,
    enum_check,
)


class ViewPreference(UUIDPrimaryKeyMixin, TenantMixin, TimestampMixin, Base):
    """A user's remembered view of a page. `user_id` NULL is the team default."""

    __tablename__ = "view_preferences"
    __table_args__ = (
        enum_check("page", ViewPage),
        enum_check("layout", ViewLayout),
        Index(
            "uq_view_preferences_user_page",
            "tenant_id",
            "user_id",
            "page",
            unique=True,
            postgresql_where=text("user_id IS NOT NULL"),
        ),
        Index(
            "uq_view_preferences_team_page",
            "tenant_id",
            "page",
            unique=True,
            postgresql_where=text("user_id IS NULL"),
        ),
    )

    user_id: Mapped[uuid.UUID | None] = mapped_column(
        ForeignKey("users.id", ondelete="CASCADE"), default=None
    )
    page: Mapped[str] = mapped_column(String(32))
    layout: Mapped[str] = mapped_column(String(16), default=ViewLayout.LIST)
    group_by: Mapped[str | None] = mapped_column(String(32), default=None)
    filters: Mapped[dict[str, Any]] = mapped_column(JSONB, default=dict)
    show_empty: Mapped[bool] = mapped_column(default=False)
    updated_by: Mapped[uuid.UUID | None] = mapped_column(default=None)


class SavedView(UUIDPrimaryKeyMixin, TenantMixin, TimestampMixin, ArchiveMixin, VersionMixin, Base):
    """A named view. User views belong to their owner; team views are shared in the workspace."""

    __tablename__ = "saved_views"
    __table_args__ = (
        enum_check("page", ViewPage),
        enum_check("layout", ViewLayout),
        enum_check("scope", SavedViewScope),
        CheckConstraint(
            "(scope = 'user') = (owner_user_id IS NOT NULL)", name="user_scope_has_owner"
        ),
        Index("ix_saved_views_tenant_page", "tenant_id", "page"),
    )

    page: Mapped[str] = mapped_column(String(32))
    name: Mapped[str] = mapped_column(String(120))
    scope: Mapped[str] = mapped_column(String(8), default=SavedViewScope.USER)
    owner_user_id: Mapped[uuid.UUID | None] = mapped_column(
        ForeignKey("users.id", ondelete="CASCADE"), default=None
    )
    layout: Mapped[str] = mapped_column(String(16), default=ViewLayout.LIST)
    group_by: Mapped[str | None] = mapped_column(String(32), default=None)
    filters: Mapped[dict[str, Any]] = mapped_column(JSONB, default=dict)
    show_empty: Mapped[bool] = mapped_column(default=False)
    # --- #603 saved view state: report sort (`-` = descending), visible columns, display hints
    sort: Mapped[str | None] = mapped_column(String(40), default=None)
    columns: Mapped[list[str] | None] = mapped_column(JSONB, default=None)
    display: Mapped[dict[str, Any]] = mapped_column(
        JSONB, default=dict, server_default=text("'{}'::jsonb")
    )
    # --- end #603
    created_by: Mapped[uuid.UUID | None] = mapped_column(default=None)
