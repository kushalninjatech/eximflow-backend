"""Membership — a user's role in one tenant, with an optional approval limit (BUILD_PROMPT §5)."""

from __future__ import annotations

import uuid
from datetime import datetime
from decimal import Decimal

from sqlalchemy import CheckConstraint, ForeignKey, String, UniqueConstraint
from sqlalchemy.orm import Mapped, mapped_column

from app.core.constants import MembershipStatus, Role
from app.db.base import (
    AuditMixin,
    Base,
    TenantMixin,
    TimestampMixin,
    UUIDPrimaryKeyMixin,
    enum_check,
)


class Membership(UUIDPrimaryKeyMixin, TenantMixin, TimestampMixin, AuditMixin, Base):
    __tablename__ = "memberships"
    __table_args__ = (
        UniqueConstraint("tenant_id", "user_id"),
        enum_check("role", Role),
        enum_check("status", MembershipStatus),
        CheckConstraint(
            "(approval_limit_amount IS NULL) = (approval_limit_currency IS NULL)",
            name="approval_limit_has_currency",
        ),
        # --- #108 AG3 wave base
        CheckConstraint(
            "(phone_approval_limit_amount IS NULL) = (phone_approval_limit_currency IS NULL)",
            name="phone_approval_limit_has_currency",
        ),
        CheckConstraint(
            "phone_approval_limit_amount IS NULL OR phone_approval_limit_amount >= 0",
            name="phone_approval_limit_non_negative",
        ),
        # --- end #108
    )

    user_id: Mapped[uuid.UUID] = mapped_column(
        ForeignKey("users.id", ondelete="CASCADE"), index=True
    )
    role: Mapped[str] = mapped_column(String(16), default=Role.VIEWER)
    status: Mapped[str] = mapped_column(String(16), default=MembershipStatus.ACTIVE)
    # Max value of a money-related action this member may approve; NULL = no limit set (role rules).
    approval_limit_amount: Mapped[Decimal | None] = mapped_column(default=None)
    approval_limit_currency: Mapped[str | None] = mapped_column(String(3), default=None)
    # A custom role replaces the fixed role's permissions and hides fields (ADR 0145). Owners
    # never have one: their access is fixed and complete.
    custom_role_id: Mapped[uuid.UUID | None] = mapped_column(
        ForeignKey("custom_roles.id", ondelete="RESTRICT"), default=None, index=True
    )
    # The member's signature image (PUT /me/signature), stored in this workspace (ADR 0078).
    signature_key: Mapped[str | None] = mapped_column(String(300), default=None)

    # --- #37 getting started
    # When this member dismissed their getting-started checklist; NULL = showing.
    getting_started_dismissed_at: Mapped[datetime | None] = mapped_column(default=None)

    # --- #108 AG3 wave base (ADR 0463)
    # The most this member may approve with a phone button; NULL = no amount may be approved by
    # button (anything with an amount steps up to the app).
    phone_approval_limit_amount: Mapped[Decimal | None] = mapped_column(default=None)
    phone_approval_limit_currency: Mapped[str | None] = mapped_column(String(3), default=None)
    # --- end #108
