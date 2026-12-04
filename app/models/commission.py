"""Commission agreements with sales representatives (party role `agent`, ADR 0411).

An agreement says who the representative covers (buyers and/or destination countries; empty means
all), what the commission is calculated on (a percentage of the FOB or invoice value, or a fixed
amount per unit or per order), when it is earned (invoice finalised or buyer paid) and for which
dates. A sales order points at the representative who brought it and the agreement that applies
(`sales_orders.agent_id`, `sales_orders.commission_agreement_id`).

Rates and amounts are finance-sensitive: readers who can't see costs and margins on sales orders
get them hidden (ADR 0145 policy, ADR 0411). Tenant data under forced RLS (migration 0525).
"""

from __future__ import annotations

import uuid
from datetime import date
from decimal import Decimal

from sqlalchemy import (
    CHAR,
    CheckConstraint,
    Date,
    ForeignKey,
    Index,
    Numeric,
    String,
    Text,
    Uuid,
    text,
)
from sqlalchemy.dialects.postgresql import ARRAY
from sqlalchemy.orm import Mapped, mapped_column

from app.core.order_constants import (
    CommissionAgreementStatus,
    CommissionBasis,
    CommissionEarnedOn,
)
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

COMMISSION_AGREEMENT_SUBJECT = "commission_agreement"

# Value bases carry a rate and nothing else; fixed bases an amount and its currency.
BASIS_FIELDS_CHECK = (
    "(basis IN ('fob_value', 'invoice_value') AND rate_pct IS NOT NULL AND amount IS NULL"
    " AND currency IS NULL)"
    " OR (basis IN ('fixed_per_unit', 'fixed_per_order') AND rate_pct IS NULL"
    " AND amount IS NOT NULL AND currency IS NOT NULL)"
)


class CommissionAgreement(
    UUIDPrimaryKeyMixin,
    TenantMixin,
    TimestampMixin,
    AuditMixin,
    ArchiveMixin,
    VersionMixin,
    Base,
):
    __tablename__ = "commission_agreements"
    __table_args__ = (
        enum_check("basis", CommissionBasis),
        enum_check("earned_on", CommissionEarnedOn),
        enum_check("status", CommissionAgreementStatus),
        CheckConstraint(BASIS_FIELDS_CHECK, name="basis_fields"),
        CheckConstraint(
            "rate_pct IS NULL OR (rate_pct > 0 AND rate_pct <= 100)", name="rate_pct_range"
        ),
        CheckConstraint("amount IS NULL OR amount > 0", name="amount_positive"),
        CheckConstraint("currency IS NULL OR currency ~ '^[A-Z]{3}$'", name="currency_format"),
        CheckConstraint("valid_to IS NULL OR valid_to >= valid_from", name="valid_dates"),
        Index("ix_commission_agreements_agent", "tenant_id", "agent_id", "status"),
    )

    agent_id: Mapped[uuid.UUID] = mapped_column(
        ForeignKey("parties.id", ondelete="RESTRICT"), index=True
    )
    name: Mapped[str] = mapped_column(String(200))
    # Empty arrays cover every buyer / every destination country.
    scope_buyer_ids: Mapped[list[uuid.UUID]] = mapped_column(
        ARRAY(Uuid()),
        default=list,
        server_default=text("'{}'"),
    )
    scope_countries: Mapped[list[str]] = mapped_column(
        ARRAY(CHAR(2)), default=list, server_default=text("'{}'")
    )
    basis: Mapped[str] = mapped_column(String(24))
    rate_pct: Mapped[Decimal | None] = mapped_column(Numeric(9, 4), default=None)
    amount: Mapped[Decimal | None] = mapped_column(default=None)
    currency: Mapped[str | None] = mapped_column(CHAR(3), default=None)
    earned_on: Mapped[str] = mapped_column(
        String(24),
        default=CommissionEarnedOn.PAYMENT_RECEIVED,
        server_default=text("'payment_received'"),
    )
    valid_from: Mapped[date] = mapped_column(Date)
    valid_to: Mapped[date | None] = mapped_column(Date, default=None)
    status: Mapped[str] = mapped_column(String(16), default=CommissionAgreementStatus.ACTIVE)
    notes: Mapped[str | None] = mapped_column(Text, default=None)
