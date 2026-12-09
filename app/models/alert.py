"""What a person did to an alert: snoozed it, handed it to a member (ADR 0700). The alert itself
is computed on read and never stored; this row is keyed by its deterministic key and stays
(harmless) when the alert is no longer produced."""

from __future__ import annotations

import uuid
from datetime import datetime

from sqlalchemy import DateTime, ForeignKey, Index, String
from sqlalchemy.orm import Mapped, mapped_column

from app.core.alert_constants import AlertKind
from app.db.base import (
    AuditMixin,
    Base,
    TenantMixin,
    TimestampMixin,
    UUIDPrimaryKeyMixin,
    VersionMixin,
    enum_check,
)


class AlertState(
    UUIDPrimaryKeyMixin,
    TenantMixin,
    TimestampMixin,
    AuditMixin,
    VersionMixin,
    Base,
):
    __tablename__ = "alert_states"
    __table_args__ = (
        enum_check("kind", AlertKind),
        Index("uq_alert_states_tenant_key", "tenant_id", "alert_key", unique=True),
        Index("ix_alert_states_assignee", "tenant_id", "assignee_user_id"),
    )

    alert_key: Mapped[str] = mapped_column(String(130))
    kind: Mapped[str] = mapped_column(String(40))
    subject_type: Mapped[str] = mapped_column(String(40))
    subject_id: Mapped[uuid.UUID] = mapped_column()
    snoozed_until: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), default=None)
    assignee_user_id: Mapped[uuid.UUID | None] = mapped_column(
        ForeignKey("users.id", ondelete="SET NULL"), default=None
    )
