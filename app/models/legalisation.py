"""Legalisation jobs (ADR 0361, DOC-15): one shipment, some of its documents and an ordered list of
steps (chamber of commerce, foreign ministry, embassy...). Three tenant tables under forced RLS
(migration 0442). A job's status is derived from its steps, never stored; fees are NUMERIC(18,4)
with their own currency per step.
"""

from __future__ import annotations

import uuid
from datetime import date
from decimal import Decimal

from sqlalchemy import CheckConstraint, Date, ForeignKey, Index, String, Text, UniqueConstraint
from sqlalchemy.orm import Mapped, mapped_column

from app.core.legalisation_constants import LegalisationStep, StepStatus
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


class LegalisationJob(
    UUIDPrimaryKeyMixin, TenantMixin, TimestampMixin, AuditMixin, ArchiveMixin, VersionMixin, Base
):
    __tablename__ = "legalisation_jobs"
    __table_args__ = (
        CheckConstraint("destination_country ~ '^[A-Z]{2}$'", name="destination_country_format"),
        Index("ix_legalisation_jobs_shipment", "tenant_id", "shipment_id", "created_at"),
    )

    shipment_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("shipments.id", ondelete="RESTRICT"))
    destination_country: Mapped[str] = mapped_column(String(2))
    needed_by: Mapped[date | None] = mapped_column(Date, default=None)
    note: Mapped[str | None] = mapped_column(Text, default=None)


class LegalisationJobDocument(TenantMixin, Base):
    """A document the job legalises (a document belongs to the job's shipment)."""

    __tablename__ = "legalisation_job_documents"

    job_id: Mapped[uuid.UUID] = mapped_column(
        ForeignKey("legalisation_jobs.id", ondelete="CASCADE"), primary_key=True
    )
    document_id: Mapped[uuid.UUID] = mapped_column(
        ForeignKey("documents.id", ondelete="RESTRICT"), primary_key=True, index=True
    )


class LegalisationStepRow(UUIDPrimaryKeyMixin, TenantMixin, Base):
    __tablename__ = "legalisation_steps"
    __table_args__ = (
        enum_check("kind", LegalisationStep),
        enum_check("status", StepStatus),
        UniqueConstraint("job_id", "position", name="uq_legalisation_steps_job_position"),
        CheckConstraint("position >= 1", name="position_positive"),
        CheckConstraint("(fee_amount IS NULL) = (fee_currency IS NULL)", name="fee_has_currency"),
        CheckConstraint("fee_amount IS NULL OR fee_amount >= 0", name="fee_not_negative"),
        CheckConstraint(
            "fee_currency IS NULL OR fee_currency ~ '^[A-Z]{3}$'", name="fee_currency_format"
        ),
        CheckConstraint("status <> 'rejected' OR reason IS NOT NULL", name="rejected_has_reason"),
    )

    job_id: Mapped[uuid.UUID] = mapped_column(
        ForeignKey("legalisation_jobs.id", ondelete="CASCADE"), index=True
    )
    position: Mapped[int]
    kind: Mapped[str] = mapped_column(String(32))
    authority_name: Mapped[str | None] = mapped_column(String(200), default=None)
    status: Mapped[str] = mapped_column(String(10), default=StepStatus.PENDING)
    submitted_on: Mapped[date | None] = mapped_column(Date, default=None)
    done_on: Mapped[date | None] = mapped_column(Date, default=None)
    reference: Mapped[str | None] = mapped_column(String(80), default=None)
    fee_amount: Mapped[Decimal | None] = mapped_column(default=None)
    fee_currency: Mapped[str | None] = mapped_column(String(3), default=None)
    reason: Mapped[str | None] = mapped_column(Text, default=None)
