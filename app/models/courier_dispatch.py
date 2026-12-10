"""Courier dispatches of original documents (ADR 0357, DOC-11): which courier, the AWB, what was
inside, to whom, and when it was sent and delivered. Tenant data under forced RLS (migration
0438). Entity scope follows the shipment (ADR 0130): every read joins it."""

from __future__ import annotations

import uuid
from datetime import datetime
from typing import Any

from sqlalchemy import CHAR, CheckConstraint, DateTime, ForeignKey, Index, String, Text
from sqlalchemy.dialects.postgresql import JSONB
from sqlalchemy.orm import Mapped, mapped_column

from app.core.courier_constants import Courier, DispatchStatus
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


class CourierDispatch(
    UUIDPrimaryKeyMixin,
    TenantMixin,
    TimestampMixin,
    AuditMixin,
    ArchiveMixin,
    VersionMixin,
    Base,
):
    __tablename__ = "courier_dispatches"
    __table_args__ = (
        enum_check("courier", Courier),
        enum_check("status", DispatchStatus),
        CheckConstraint("version >= 1", name="version_positive"),
        Index("ix_courier_dispatches_shipment", "tenant_id", "shipment_id", "created_at", "id"),
    )

    shipment_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("shipments.id", ondelete="RESTRICT"))
    document_set_id: Mapped[uuid.UUID | None] = mapped_column(
        ForeignKey("document_sets.id", ondelete="RESTRICT"), default=None, index=True
    )
    courier: Mapped[str] = mapped_column(String(12))
    courier_name: Mapped[str | None] = mapped_column(String(80), default=None)
    awb: Mapped[str] = mapped_column(String(40))
    recipient_party_id: Mapped[uuid.UUID | None] = mapped_column(
        ForeignKey("parties.id", ondelete="RESTRICT"), default=None, index=True
    )
    recipient_name: Mapped[str] = mapped_column(String(200))
    recipient_country: Mapped[str] = mapped_column(CHAR(2))
    # [{document_id | null, label, originals, copies}], validated by the schema.
    contents: Mapped[list[dict[str, Any]]] = mapped_column(JSONB)
    status: Mapped[str] = mapped_column(String(10), default=DispatchStatus.PREPARED.value)
    sent_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), default=None)
    delivered_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), default=None)
    note: Mapped[str | None] = mapped_column(Text, default=None)
