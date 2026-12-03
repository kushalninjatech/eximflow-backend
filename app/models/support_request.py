"""A customer's message to the EximFlow team from the app (ST-02 "Report this", SH-05 help menu).

Stored in the workspace so its own audit shows it and nothing is lost when mail is down; delivered
to the support inbox through the outbox (`support.email`). Never edited after it is sent.
"""

from __future__ import annotations

from sqlalchemy import CheckConstraint, Index, String, Text
from sqlalchemy.orm import Mapped, mapped_column

from app.core.record_constants import SupportRequestKind
from app.db.base import (
    AuditMixin,
    Base,
    TenantMixin,
    TimestampMixin,
    UUIDPrimaryKeyMixin,
    enum_check,
)


class SupportRequest(UUIDPrimaryKeyMixin, TenantMixin, TimestampMixin, AuditMixin, Base):
    __tablename__ = "support_requests"
    __table_args__ = (
        enum_check("kind", SupportRequestKind),
        CheckConstraint("char_length(message) BETWEEN 1 AND 2000", name="message_length"),
        CheckConstraint(
            "error_reference IS NULL OR error_reference ~ '^[A-Za-z0-9._:-]{1,100}$'",
            name="error_reference_format",
        ),
        Index("uq_support_requests_reference", "tenant_id", "reference", unique=True),
    )

    # "SUP-" + 8 characters, shown to the customer so support can find the row.
    reference: Mapped[str] = mapped_column(String(16))
    kind: Mapped[str] = mapped_column(String(16))
    message: Mapped[str] = mapped_column(Text)
    # The problem+json `request_id` / trace id of the error being reported.
    error_reference: Mapped[str | None] = mapped_column(String(100), default=None)
    page: Mapped[str | None] = mapped_column(String(300), default=None)
    user_agent: Mapped[str | None] = mapped_column(String(300), default=None)
