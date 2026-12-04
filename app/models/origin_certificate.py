"""Certificates of origin per shipment (ADR 0359): which certificate, under which agreement, for
which lines, applied when and issued with what number. Tenant-scoped with forced RLS (migration
0440). The form codes and agreements come from the exporting country's pack, or from what a person
types when the pack lists none; origin itself is what the person states (determination is E06's).
"""

from __future__ import annotations

import uuid
from datetime import date
from enum import StrEnum
from typing import Final

from sqlalchemy import CHAR, CheckConstraint, Date, ForeignKey, Index, String, Text
from sqlalchemy.orm import Mapped, mapped_column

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
from app.packs.origin import OriginKind


class OriginCertificateStatus(StrEnum):
    DRAFT = "draft"
    APPLIED = "applied"
    ISSUED = "issued"
    REJECTED = "rejected"
    CANCELLED = "cancelled"


S = OriginCertificateStatus
# draft -> applied -> issued; applied -> rejected (reason); any non-issued -> cancelled (reason).
ORIGIN_TRANSITIONS: Final[dict[OriginCertificateStatus, frozenset[OriginCertificateStatus]]] = {
    S.DRAFT: frozenset({S.APPLIED, S.CANCELLED}),
    S.APPLIED: frozenset({S.ISSUED, S.REJECTED, S.CANCELLED}),
    S.REJECTED: frozenset({S.CANCELLED}),
    S.ISSUED: frozenset(),
    S.CANCELLED: frozenset(),
}


class OriginCertificate(
    UUIDPrimaryKeyMixin,
    TenantMixin,
    TimestampMixin,
    AuditMixin,
    VersionMixin,
    ArchiveMixin,
    Base,
):
    __tablename__ = "origin_certificates"
    __table_args__ = (
        enum_check("kind", OriginKind),
        enum_check("status", OriginCertificateStatus),
        CheckConstraint(
            "kind <> 'preferential' OR agreement_code IS NOT NULL", name="preferential_agreement"
        ),
        CheckConstraint(
            "status <> 'issued' OR (certificate_no IS NOT NULL AND issued_on IS NOT NULL)",
            name="issued_has_number",
        ),
        CheckConstraint(
            "status NOT IN ('rejected', 'cancelled') OR reason IS NOT NULL", name="closed_reason"
        ),
        CheckConstraint("exporting_country ~ '^[A-Z]{2}$'", name="exporting_country_format"),
        CheckConstraint("importing_country ~ '^[A-Z]{2}$'", name="importing_country_format"),
        Index("ix_origin_certificates_shipment", "shipment_id", "created_at"),
    )

    shipment_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("shipments.id", ondelete="RESTRICT"))
    kind: Mapped[str] = mapped_column(String(20))
    form_code: Mapped[str] = mapped_column(String(30))
    form_name: Mapped[str] = mapped_column(String(160))
    agreement_code: Mapped[str | None] = mapped_column(String(30), default=None)
    issuing_body_party_id: Mapped[uuid.UUID | None] = mapped_column(
        ForeignKey("parties.id", ondelete="RESTRICT"), default=None, index=True
    )
    exporting_country: Mapped[str] = mapped_column(CHAR(2))
    importing_country: Mapped[str] = mapped_column(CHAR(2))
    status: Mapped[str] = mapped_column(String(10), default=OriginCertificateStatus.DRAFT)
    applied_on: Mapped[date | None] = mapped_column(Date, default=None)
    application_ref: Mapped[str | None] = mapped_column(String(60), default=None)
    certificate_no: Mapped[str | None] = mapped_column(String(60), default=None)
    issued_on: Mapped[date | None] = mapped_column(Date, default=None)
    issued_document_id: Mapped[uuid.UUID | None] = mapped_column(
        ForeignKey("documents.id", ondelete="RESTRICT"), default=None, index=True
    )
    reason: Mapped[str | None] = mapped_column(Text, default=None)
    # Filled by E06's FTA worksheets (BM-118): a reference to the origin determination.
    worksheet_ref: Mapped[str | None] = mapped_column(String(80), default=None)


class OriginCertificateLine(TenantMixin, Base):
    """A shipment line the certificate covers, with the origin the person states."""

    __tablename__ = "origin_certificate_lines"
    __table_args__ = (
        CheckConstraint("origin_country ~ '^[A-Z]{2}$'", name="origin_country_format"),
        CheckConstraint(
            "origin_criterion IS NULL OR length(btrim(origin_criterion)) > 0",
            name="origin_criterion_not_blank",
        ),
    )

    certificate_id: Mapped[uuid.UUID] = mapped_column(
        ForeignKey("origin_certificates.id", ondelete="CASCADE"), primary_key=True
    )
    shipment_line_id: Mapped[uuid.UUID] = mapped_column(
        ForeignKey("shipment_lines.id", ondelete="RESTRICT"), primary_key=True, index=True
    )
    origin_country: Mapped[str] = mapped_column(CHAR(2))
    origin_criterion: Mapped[str | None] = mapped_column(String(10), default=None)
