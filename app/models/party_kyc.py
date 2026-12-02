"""KYC files of a party: licences, registrations, bank letters... with their expiry (PTY-03i,
PTY-13; ADR 0131). The file itself is a document (stored, scanned and versioned by
`DocumentService`); its status is computed from the dates, never stored."""

from __future__ import annotations

import uuid
from datetime import date

from sqlalchemy import CheckConstraint, Date, ForeignKey, Index, String, Text
from sqlalchemy.orm import Mapped, mapped_column

from app.core.masters_constants import KycDocumentKind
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


class PartyKycDocument(
    UUIDPrimaryKeyMixin, TenantMixin, TimestampMixin, AuditMixin, ArchiveMixin, VersionMixin, Base
):
    __tablename__ = "party_kyc_documents"
    __table_args__ = (
        enum_check("kind", KycDocumentKind),
        CheckConstraint(
            "expires_on IS NULL OR issued_on IS NULL OR expires_on >= issued_on",
            name="validity_order",
        ),
        Index("ix_party_kyc_documents_party", "tenant_id", "party_id"),
        Index("ix_party_kyc_documents_expires_on", "tenant_id", "expires_on"),
    )

    party_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("parties.id", ondelete="RESTRICT"))
    kind: Mapped[str] = mapped_column(String(32))
    title: Mapped[str | None] = mapped_column(String(200), default=None)
    number: Mapped[str | None] = mapped_column(String(100), default=None)
    issuer: Mapped[str | None] = mapped_column(String(200), default=None)
    issuing_country: Mapped[str | None] = mapped_column(String(2), default=None)
    issued_on: Mapped[date | None] = mapped_column(Date, default=None)
    expires_on: Mapped[date | None] = mapped_column(Date, default=None)
    document_id: Mapped[uuid.UUID | None] = mapped_column(
        ForeignKey("documents.id", ondelete="SET NULL"), default=None
    )
    notes: Mapped[str | None] = mapped_column(Text, default=None)
