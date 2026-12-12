"""A lead source: one channel (a website form, a B2B marketplace, a forwarding automation) that
posts buyer leads to its own signed intake URL; each lead becomes an enquiry (ticket #316).

`token` is the long random id in the public URL (unique across workspaces, so the intake route
finds the workspace through a SECURITY DEFINER lookup that returns the tenant id only). The HMAC
secret is stored encrypted (`app.db.field_encryption`, AES-GCM bound to the tenant and column) and
shown only by create and rotate.
"""

from __future__ import annotations

import uuid
from datetime import datetime
from typing import Any

from sqlalchemy import ForeignKey, Index, LargeBinary, String, text
from sqlalchemy.dialects.postgresql import JSONB
from sqlalchemy.orm import Mapped, mapped_column

from app.core.order_constants import LeadAuthMode, LeadSourceKind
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


class LeadSource(
    UUIDPrimaryKeyMixin,
    TenantMixin,
    TimestampMixin,
    AuditMixin,
    ArchiveMixin,
    VersionMixin,
    Base,
):
    __tablename__ = "lead_sources"
    __table_args__ = (
        enum_check("kind", LeadSourceKind),
        enum_check("auth_mode", LeadAuthMode),
        Index(
            "uq_lead_sources_tenant_name",
            "tenant_id",
            "name",
            unique=True,
            postgresql_where=text("archived_at IS NULL"),
        ),
    )

    name: Mapped[str] = mapped_column(String(120))
    kind: Mapped[str] = mapped_column(String(16))
    # Which marketplace (free text code: indiamart, tradeindia, alibaba...); None for others.
    marketplace: Mapped[str | None] = mapped_column(String(32), default=None)
    token: Mapped[str] = mapped_column(String(64), unique=True)
    secret_encrypted: Mapped[bytes | None] = mapped_column(LargeBinary, default=None)
    auth_mode: Mapped[str] = mapped_column(String(8), default=LeadAuthMode.HMAC.value)
    # Our lead field -> the sender's key (dotted for nested JSON: `RESPONSE.SENDER_NAME`).
    field_map: Mapped[dict[str, Any]] = mapped_column(JSONB, default=dict)
    default_owner_id: Mapped[uuid.UUID | None] = mapped_column(
        ForeignKey("users.id", ondelete="SET NULL"), default=None
    )
    enabled: Mapped[bool] = mapped_column(default=True, server_default=text("true"))
    last_lead_at: Mapped[datetime | None] = mapped_column(default=None)
