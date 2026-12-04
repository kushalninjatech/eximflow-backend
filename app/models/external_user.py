"""Outside people: accounts for a customs broker, forwarder, buyer or supplier contact with access
to chosen records of one workspace (ADR 0410). They are never members: no membership, role or
permission, and they sign in to the portal only (later tickets of #12).
"""

from __future__ import annotations

import uuid
from datetime import datetime

from sqlalchemy import CheckConstraint, ForeignKey, Index, String, func, text
from sqlalchemy.orm import Mapped, mapped_column

from app.core.constants import (
    ExternalAccessMode,
    ExternalGrantSubject,
    ExternalUserKind,
    ExternalUserStatus,
)
from app.db.base import (
    ArchiveMixin,
    Base,
    TenantMixin,
    TimestampMixin,
    UUIDPrimaryKeyMixin,
    VersionMixin,
    enum_check,
)


class ExternalUser(
    UUIDPrimaryKeyMixin, TenantMixin, TimestampMixin, ArchiveMixin, VersionMixin, Base
):
    """One outside person in one workspace, linked to their company (a live party whose roles
    match `kind`). `access_mode` says whether they see every record of that party in their role
    or only the records granted in `external_access_grants`."""

    __tablename__ = "external_users"
    __table_args__ = (
        enum_check("kind", ExternalUserKind),
        enum_check("status", ExternalUserStatus),
        enum_check("access_mode", ExternalAccessMode),
        CheckConstraint("length(trim(name)) > 0", name="name_not_blank"),
        CheckConstraint("length(trim(email)) > 0", name="email_not_blank"),
        # One live outside person per address in a workspace.
        Index(
            "ux_external_users_tenant_email_live",
            "tenant_id",
            text("lower(email)"),
            unique=True,
            postgresql_where=text("archived_at IS NULL"),
        ),
        # The portal resolver's lookup: one row per (workspace, Clerk user).
        Index(
            "ux_external_users_tenant_auth_subject",
            "tenant_id",
            "auth_subject",
            unique=True,
            postgresql_where=text("auth_subject IS NOT NULL"),
        ),
        Index("ix_external_users_tenant_party", "tenant_id", "party_id"),
        Index("ix_external_users_tenant_created", "tenant_id", "created_at", "id"),
    )

    party_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("parties.id"))
    # Stored trimmed and lower-cased (ADR 0410 §1).
    email: Mapped[str] = mapped_column(String(320))
    name: Mapped[str] = mapped_column(String(200))
    kind: Mapped[str] = mapped_column(String(16))
    # BCP 47 tag the portal speaks to them in.
    language: Mapped[str] = mapped_column(String(35), default="en", server_default=text("'en'"))
    status: Mapped[str] = mapped_column(
        String(16), default=ExternalUserStatus.INVITED.value, server_default=text("'invited'")
    )
    access_mode: Mapped[str] = mapped_column(String(16))
    # The Clerk user id, stored by the portal sign-in resolver once the invitation is accepted.
    auth_subject: Mapped[str | None] = mapped_column(String(255), default=None)
    # The provider's invitation id, once a write has seen it on the sent outbox item.
    invitation_external_id: Mapped[str | None] = mapped_column(String(255), default=None)
    invited_by: Mapped[uuid.UUID | None] = mapped_column(default=None)
    invited_at: Mapped[datetime] = mapped_column(server_default=func.now())
    invite_expires_at: Mapped[datetime | None] = mapped_column(default=None)
    last_seen_at: Mapped[datetime | None] = mapped_column(default=None)


class ExternalAccessGrant(UUIDPrimaryKeyMixin, TenantMixin, Base):
    """One record an outside person in `selected` mode may see. Replaced as a set; kept when the
    person is archived (history)."""

    __tablename__ = "external_access_grants"
    __table_args__ = (
        enum_check("subject_type", ExternalGrantSubject),
        Index(
            "ux_external_access_grants_subject",
            "external_user_id",
            "subject_type",
            "subject_id",
            unique=True,
        ),
        # Who outside can see a given shipment or purchase order (portal read tickets).
        Index(
            "ix_external_access_grants_tenant_subject", "tenant_id", "subject_type", "subject_id"
        ),
    )

    external_user_id: Mapped[uuid.UUID] = mapped_column(
        ForeignKey("external_users.id", ondelete="CASCADE")
    )
    subject_type: Mapped[str] = mapped_column(String(32))
    subject_id: Mapped[uuid.UUID]
    created_at: Mapped[datetime] = mapped_column(server_default=func.now())
