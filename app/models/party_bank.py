"""Bank accounts of parties (suppliers we pay, buyers who pay us), with second-person
verification (PTY-03d, PTY-06, PTY-07; ADR 0079).

Every identifying field is encrypted at rest (ADR 0067). Any change to the account's details
resets verification, and a recently changed account blocks payments even once verified.
"""

from __future__ import annotations

import uuid
from datetime import datetime

from sqlalchemy import CheckConstraint, ForeignKey, Index, String, text
from sqlalchemy.orm import Mapped, mapped_column

from app.core.access_constants import BankVerificationMethod, BankVerificationStatus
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
from app.models.company import _BankDetails


class PartyBankAccount(
    _BankDetails,
    UUIDPrimaryKeyMixin,
    TenantMixin,
    TimestampMixin,
    AuditMixin,
    ArchiveMixin,
    VersionMixin,
    Base,
):
    __tablename__ = "party_bank_accounts"
    __table_args__ = (
        enum_check("verification_status", BankVerificationStatus),
        enum_check("verification_method", BankVerificationMethod, nullable=True),
        CheckConstraint(
            "verification_status <> 'verified' OR (verified_by IS NOT NULL AND verified_at IS NOT "
            "NULL AND verified_by <> details_changed_by)",
            name="verified_by_second_person",
        ),
        Index(
            "uq_party_bank_accounts_default",
            "tenant_id",
            "party_id",
            "currency",
            unique=True,
            postgresql_where=text("is_default AND archived_at IS NULL"),
        ),
    )

    party_id: Mapped[uuid.UUID] = mapped_column(
        ForeignKey("parties.id", ondelete="CASCADE"), index=True
    )
    verification_status: Mapped[str] = mapped_column(
        String(16), default=BankVerificationStatus.UNVERIFIED
    )
    verified_by: Mapped[uuid.UUID | None] = mapped_column(default=None)
    verified_at: Mapped[datetime | None] = mapped_column(default=None)
    verification_method: Mapped[str | None] = mapped_column(String(16), default=None)
    verification_note: Mapped[str | None] = mapped_column(String(500), default=None)
    # Who last entered or changed the bank details, and when (creation counts as a change).
    details_changed_by: Mapped[uuid.UUID] = mapped_column()
    details_changed_at: Mapped[datetime] = mapped_column()
