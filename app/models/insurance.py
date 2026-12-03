"""Insurance policies (ADR 0354): one table for marine open covers, single-voyage policies and
credit policies, with the credit buyer limits as a child table (E09 looks them up per buyer).
Both tables are tenant data under forced RLS (migration 0434). The status is computed on read."""

from __future__ import annotations

import uuid
from datetime import date
from decimal import Decimal
from typing import Any

from sqlalchemy import CheckConstraint, Date, ForeignKey, Index, String, Text, text
from sqlalchemy.dialects.postgresql import JSONB
from sqlalchemy.orm import Mapped, mapped_column

from app.core.insurance_constants import BuyerLimitStatus, PolicyKind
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


class InsurancePolicy(
    UUIDPrimaryKeyMixin,
    TenantMixin,
    TimestampMixin,
    AuditMixin,
    ArchiveMixin,
    VersionMixin,
    Base,
):
    __tablename__ = "insurance_policies"
    __table_args__ = (
        enum_check("kind", PolicyKind),
        CheckConstraint("valid_to >= valid_from", name="valid_dates"),
        CheckConstraint("currency ~ '^[A-Z]{3}$'", name="currency_format"),
        Index(
            "uq_insurance_policies_tenant_no_live",
            "tenant_id",
            "policy_no",
            unique=True,
            postgresql_where=text("archived_at IS NULL"),
        ),
        Index("ix_insurance_policies_valid", "tenant_id", "valid_to", "id"),
    )

    kind: Mapped[str] = mapped_column(String(16))
    policy_no: Mapped[str] = mapped_column(String(60))
    insurer_party_id: Mapped[uuid.UUID | None] = mapped_column(
        ForeignKey("parties.id", ondelete="RESTRICT"), default=None, index=True
    )
    insurer_name: Mapped[str] = mapped_column(String(200))
    broker_name: Mapped[str | None] = mapped_column(String(200), default=None)
    currency: Mapped[str] = mapped_column(String(3))
    valid_from: Mapped[date] = mapped_column(Date)
    valid_to: Mapped[date] = mapped_column(Date)
    # Typed blocks validated by Pydantic; exactly the one that matches `kind` is present.
    marine: Mapped[dict[str, Any] | None] = mapped_column(JSONB, default=None)
    # Credit terms without the buyer limits, which live in `insurance_buyer_limits`.
    credit: Mapped[dict[str, Any] | None] = mapped_column(JSONB, default=None)
    notes: Mapped[str | None] = mapped_column(Text, default=None)


class InsuranceBuyerLimit(UUIDPrimaryKeyMixin, TenantMixin, TimestampMixin, Base):
    """What the credit insurer approved (or refused) on one buyer, under one policy."""

    __tablename__ = "insurance_buyer_limits"
    __table_args__ = (
        enum_check("status", BuyerLimitStatus),
        CheckConstraint("limit_amount >= 0", name="limit_amount_nonneg"),
        CheckConstraint("limit_currency ~ '^[A-Z]{3}$'", name="limit_currency_format"),
        Index("uq_insurance_buyer_limits_policy_party", "policy_id", "party_id", unique=True),
        Index("ix_insurance_buyer_limits_party", "tenant_id", "party_id"),
    )

    policy_id: Mapped[uuid.UUID] = mapped_column(
        ForeignKey("insurance_policies.id", ondelete="CASCADE")
    )
    party_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("parties.id", ondelete="RESTRICT"))
    limit_amount: Mapped[Decimal]
    limit_currency: Mapped[str] = mapped_column(String(3))
    status: Mapped[str] = mapped_column(String(12))
    valid_to: Mapped[date | None] = mapped_column(Date, default=None)
