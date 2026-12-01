"""Invitations to a workspace (SET-06, ONB-03, ACC-03; ADR 0077).

The auth provider emails the link (through the outbox); accepting it creates the provider's
membership, which reaches us through its webhook. The invited role lives here, never at the
provider: the webhook's new membership takes the role of the open invitation for that email.
"""

from __future__ import annotations

import uuid
from datetime import datetime

from sqlalchemy import ForeignKey, Index, String, text
from sqlalchemy.orm import Mapped, mapped_column

from app.core.access_constants import InvitationStatus
from app.core.constants import Role
from app.db.base import (
    AuditMixin,
    Base,
    TenantMixin,
    TimestampMixin,
    UUIDPrimaryKeyMixin,
    enum_check,
)


class Invitation(UUIDPrimaryKeyMixin, TenantMixin, TimestampMixin, AuditMixin, Base):
    __tablename__ = "invitations"
    __table_args__ = (
        enum_check("role", Role),
        enum_check("status", InvitationStatus),
        # One open invitation per address.
        Index(
            "uq_invitations_open_email",
            "tenant_id",
            "email",
            unique=True,
            postgresql_where=text("status IN ('pending', 'sent')"),
        ),
    )

    # Stored lower-cased.
    email: Mapped[str] = mapped_column(String(320))
    role: Mapped[str] = mapped_column(String(16))
    status: Mapped[str] = mapped_column(String(16), default=InvitationStatus.PENDING)
    expires_at: Mapped[datetime] = mapped_column()
    # The outbox item that asks the auth provider to send it; its provider message id is the
    # provider's invitation id once sent.
    outbox_item_id: Mapped[uuid.UUID | None] = mapped_column(
        ForeignKey("outbox.id", ondelete="SET NULL"), default=None
    )
    external_id: Mapped[str | None] = mapped_column(String(255), default=None)
    accepted_at: Mapped[datetime | None] = mapped_column(default=None)
    membership_id: Mapped[uuid.UUID | None] = mapped_column(
        ForeignKey("memberships.id", ondelete="SET NULL"), default=None
    )
    revoked_at: Mapped[datetime | None] = mapped_column(default=None)
    revoked_by: Mapped[uuid.UUID | None] = mapped_column(default=None)
