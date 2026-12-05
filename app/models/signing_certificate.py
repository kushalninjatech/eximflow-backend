"""A signatory's signing certificate (ADR 0362).

`encrypted_pkcs12` holds the key and certificate chain as a password-less PKCS#12 archive sealed
by field encryption (ADR 0067; AES-256-GCM under a data key wrapped by the KMS port, bound to the
tenant, table and column). It is opened only by `SigningCertificateRepository.open_material`, in
memory, while a document is signed. Everything else on the row is public certificate metadata.

`signatory_id` is the id of a signatory inside `tenants.signatories` (JSON), so it has no FK.
One active (not archived) certificate per signatory; replacing one archives the old row.
"""

from __future__ import annotations

import uuid
from datetime import datetime

from sqlalchemy import CHAR, CheckConstraint, Index, LargeBinary, String, Text, text
from sqlalchemy.orm import Mapped, mapped_column

from app.db.base import Base, TenantMixin, TimestampMixin, UUIDPrimaryKeyMixin


class SigningCertificate(UUIDPrimaryKeyMixin, TenantMixin, TimestampMixin, Base):
    __tablename__ = "signing_certificates"
    __table_args__ = (
        CheckConstraint("fingerprint_sha256 ~ '^[0-9a-f]{64}$'", name="fingerprint_format"),
        CheckConstraint("not_after > not_before", name="validity_order"),
        Index(
            "uq_signing_certificates_active",
            "tenant_id",
            "signatory_id",
            unique=True,
            postgresql_where=text("archived_at IS NULL"),
        ),
    )

    signatory_id: Mapped[uuid.UUID]
    # Ciphertext only (`enc:v1:…` bytes); never plaintext, never logged.
    encrypted_pkcs12: Mapped[bytes] = mapped_column(LargeBinary)
    subject: Mapped[str] = mapped_column(Text)
    issuer: Mapped[str] = mapped_column(Text)
    serial: Mapped[str] = mapped_column(String(80))
    not_before: Mapped[datetime]
    not_after: Mapped[datetime]
    fingerprint_sha256: Mapped[str] = mapped_column(CHAR(64))
    uploaded_by: Mapped[uuid.UUID | None] = mapped_column(default=None)
    archived_at: Mapped[datetime | None] = mapped_column(default=None)
