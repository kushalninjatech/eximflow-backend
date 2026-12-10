"""Tax returns read back for the refund pre-check (#864): one row per uploaded return (versioned
per kind, tax id and period) and its export lines. The raw file is not kept; the lines are the
evidence the check uses."""

from __future__ import annotations

import uuid
from datetime import date, datetime
from decimal import Decimal

from sqlalchemy import CheckConstraint, Date, ForeignKey, Index, String, text
from sqlalchemy.orm import Mapped, mapped_column

from app.db.base import AuditMixin, Base, TenantMixin, TimestampMixin, UUIDPrimaryKeyMixin
from app.db.entities import EntityScopedMixin


class TaxReturnUpload(
    EntityScopedMixin, UUIDPrimaryKeyMixin, TenantMixin, TimestampMixin, AuditMixin, Base
):
    __tablename__ = "tax_return_uploads"
    __table_args__ = (
        CheckConstraint("kind_code ~ '^[A-Z][A-Z0-9_]{1,47}$'", name="kind_code_format"),
        CheckConstraint("period ~ '^[0-9]{4}-(0[1-9]|1[0-2])$'", name="period_format"),
        CheckConstraint("version >= 1", name="version_positive"),
        CheckConstraint("line_count >= 0", name="line_count_non_negative"),
        Index(
            "uq_tax_return_uploads_version",
            "tenant_id",
            "kind_code",
            "tax_id",
            "period",
            "version",
            unique=True,
        ),
        Index(
            "uq_tax_return_uploads_current",
            "tenant_id",
            "kind_code",
            "tax_id",
            "period",
            unique=True,
            postgresql_where=text("superseded_at IS NULL"),
        ),
        Index("ix_tax_return_uploads_recent", "tenant_id", text("created_at DESC"), "id"),
    )

    pack_code: Mapped[str] = mapped_column(String(8))
    kind_code: Mapped[str] = mapped_column(String(48))
    tax_id: Mapped[str] = mapped_column(String(32))
    period: Mapped[str] = mapped_column(String(7))
    version: Mapped[int] = mapped_column()
    superseded_at: Mapped[datetime | None] = mapped_column(default=None)
    filename: Mapped[str] = mapped_column(String(255))
    sha256: Mapped[str] = mapped_column(String(64))
    line_count: Mapped[int] = mapped_column()


def _non_negative(column: str) -> CheckConstraint:
    return CheckConstraint(f"{column} >= 0", name=f"{column}_non_negative")


class TaxReturnLine(UUIDPrimaryKeyMixin, TenantMixin, TimestampMixin, Base):
    __tablename__ = "tax_return_lines"
    __table_args__ = (
        Index("uq_tax_return_lines_line_no", "upload_id", "line_no", unique=True),
        _non_negative("invoice_value"),
        _non_negative("taxable_value"),
        _non_negative("tax_amount"),
        _non_negative("cess_amount"),
    )

    upload_id: Mapped[uuid.UUID] = mapped_column(
        ForeignKey("tax_return_uploads.id", ondelete="CASCADE"), index=True
    )
    line_no: Mapped[int] = mapped_column()
    tax_paid: Mapped[bool] = mapped_column()
    invoice_number: Mapped[str] = mapped_column(String(64))
    invoice_date: Mapped[date | None] = mapped_column(Date, default=None)
    currency: Mapped[str] = mapped_column(String(3))
    invoice_value: Mapped[Decimal | None] = mapped_column(default=None)
    taxable_value: Mapped[Decimal | None] = mapped_column(default=None)
    tax_amount: Mapped[Decimal | None] = mapped_column(default=None)
    cess_amount: Mapped[Decimal | None] = mapped_column(default=None)
    port_code: Mapped[str | None] = mapped_column(String(16), default=None)
    declaration_number: Mapped[str | None] = mapped_column(String(35), default=None)
    declaration_date: Mapped[date | None] = mapped_column(Date, default=None)
