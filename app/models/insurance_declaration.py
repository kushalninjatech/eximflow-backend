"""Insurance declarations (ADR 0354, "Declarations"): one shipment declared to the insurer under a
marine policy, with the insured value and premium computed from the policy's terms. The row is
entity-scoped through its shipment (ADR 0130; the `set_entity_id` trigger takes the entity from
the shipment) and tenant data under forced RLS (migration 0435)."""

from __future__ import annotations

import uuid
from datetime import date, datetime
from decimal import Decimal
from enum import StrEnum
from typing import Final

from sqlalchemy import CheckConstraint, Date, ForeignKey, Index, Numeric, String, Text, text
from sqlalchemy.orm import Mapped, mapped_column

from app.core.shipment_constants import IncotermCode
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
from app.db.entities import EntityScopedMixin


class InsuranceDeclarationStatus(StrEnum):
    DRAFT = "draft"
    DECLARED = "declared"
    CERTIFIED = "certified"
    CANCELLED = "cancelled"


# From -> the statuses it may move to. A certified declaration is final; a cancelled one too.
DECLARATION_TRANSITIONS: Final[
    dict[InsuranceDeclarationStatus, frozenset[InsuranceDeclarationStatus]]
] = {
    InsuranceDeclarationStatus.DRAFT: frozenset(
        {InsuranceDeclarationStatus.DECLARED, InsuranceDeclarationStatus.CANCELLED}
    ),
    InsuranceDeclarationStatus.DECLARED: frozenset(
        {InsuranceDeclarationStatus.CERTIFIED, InsuranceDeclarationStatus.CANCELLED}
    ),
    InsuranceDeclarationStatus.CERTIFIED: frozenset(),
    InsuranceDeclarationStatus.CANCELLED: frozenset(),
}


# What a policy's usage counts: declared to the insurer, with or without its certificate.
COUNTED_STATUSES: Final = (
    InsuranceDeclarationStatus.DECLARED.value,
    InsuranceDeclarationStatus.CERTIFIED.value,
)


class InsuranceDeclaration(
    EntityScopedMixin,
    UUIDPrimaryKeyMixin,
    TenantMixin,
    TimestampMixin,
    AuditMixin,
    ArchiveMixin,
    VersionMixin,
    Base,
):
    __tablename__ = "insurance_declarations"
    __table_args__ = (
        enum_check("status", InsuranceDeclarationStatus),
        enum_check("incoterm", IncotermCode),
        CheckConstraint("currency ~ '^[A-Z]{3}$'", name="currency_format"),
        CheckConstraint("invoice_currency ~ '^[A-Z]{3}$'", name="invoice_currency_format"),
        CheckConstraint(
            "freight_currency IS NULL OR freight_currency ~ '^[A-Z]{3}$'",
            name="freight_currency_format",
        ),
        CheckConstraint(
            "(freight_amount IS NULL) = (freight_currency IS NULL)", name="freight_has_currency"
        ),
        CheckConstraint(
            "status <> 'certified' OR certificate_no IS NOT NULL", name="certified_has_number"
        ),
        CheckConstraint(
            "status <> 'cancelled' OR cancel_reason IS NOT NULL", name="cancelled_has_reason"
        ),
        CheckConstraint(
            "status NOT IN ('declared', 'certified') OR declared_at IS NOT NULL",
            name="declared_has_stamp",
        ),
        # One live declaration per shipment: a cancelled or archived one frees the shipment.
        Index(
            "uq_insurance_declarations_shipment_live",
            "tenant_id",
            "shipment_id",
            unique=True,
            postgresql_where=text("status <> 'cancelled' AND archived_at IS NULL"),
        ),
        Index("uq_insurance_declarations_tenant_ref", "tenant_id", "ref", unique=True),
        Index("ix_insurance_declarations_policy", "policy_id", "status"),
        Index("ix_insurance_declarations_created", "tenant_id", "created_at", "id"),
    )

    ref: Mapped[str] = mapped_column(String(40))
    policy_id: Mapped[uuid.UUID] = mapped_column(
        ForeignKey("insurance_policies.id", ondelete="RESTRICT")
    )
    shipment_id: Mapped[uuid.UUID] = mapped_column(
        ForeignKey("shipments.id", ondelete="RESTRICT"), index=True
    )
    buyer_name: Mapped[str] = mapped_column(String(120))
    origin: Mapped[str] = mapped_column(String(120))
    destination: Mapped[str] = mapped_column(String(120))
    mode: Mapped[str] = mapped_column(String(12))
    departure_date: Mapped[date] = mapped_column(Date)
    goods_description: Mapped[str] = mapped_column(Text)
    incoterm: Mapped[str] = mapped_column(String(3))
    invoice_amount: Mapped[Decimal]
    invoice_currency: Mapped[str] = mapped_column(String(3))
    freight_amount: Mapped[Decimal | None] = mapped_column(default=None)
    freight_currency: Mapped[str | None] = mapped_column(String(3), default=None)
    cif_amount: Mapped[Decimal]
    insured_amount: Mapped[Decimal]
    premium_amount: Mapped[Decimal]
    currency: Mapped[str] = mapped_column(String(3))
    uplift_pct: Mapped[Decimal] = mapped_column(Numeric(7, 4))
    rate_pct: Mapped[Decimal] = mapped_column(Numeric(9, 6))
    status: Mapped[str] = mapped_column(String(10), default=InsuranceDeclarationStatus.DRAFT.value)
    certificate_no: Mapped[str | None] = mapped_column(String(60), default=None)
    declared_at: Mapped[datetime | None] = mapped_column(default=None)
    declared_by: Mapped[uuid.UUID | None] = mapped_column(default=None)
    # The policy's declare-within days when it was declared: later policy edits don't flip `late`.
    declare_within_days: Mapped[int | None] = mapped_column(default=None)
    cancel_reason: Mapped[str | None] = mapped_column(Text, default=None)
