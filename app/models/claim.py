"""Claims (ADR 0378, CLM-01/02): a claim received from a buyer or filed with an insurer, a carrier
or a supplier, and the claim's own timeline. Both tables are tenant data under forced RLS
(migration 0469).

Amounts are NUMERIC(18,4) in the claim's one currency; `fx_rate` NUMERIC(18,6) is 1 `currency` in
the workspace base currency. Deadlines are dates; the time bar is the nearest open one (computed).
"""

from __future__ import annotations

import uuid
from datetime import date, datetime
from decimal import Decimal
from typing import Any

from sqlalchemy import (
    CheckConstraint,
    Date,
    ForeignKey,
    Index,
    Numeric,
    String,
    Text,
    UniqueConstraint,
    func,
)
from sqlalchemy.dialects.postgresql import JSONB
from sqlalchemy.orm import Mapped, mapped_column

from app.core.claim_constants import (
    ClaimDirection,
    ClaimEventKind,
    ClaimEvidenceKind,
    ClaimKind,
    ClaimStatus,
    CounterpartyRole,
    RootCause,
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

Rate6 = Numeric(18, 6)


class Claim(
    UUIDPrimaryKeyMixin,
    TenantMixin,
    TimestampMixin,
    AuditMixin,
    ArchiveMixin,
    VersionMixin,
    Base,
):
    __tablename__ = "claims"
    __table_args__ = (
        Index("uq_claims_tenant_ref", "tenant_id", "ref", unique=True),
        enum_check("kind", ClaimKind),
        enum_check("direction", ClaimDirection),
        enum_check("status", ClaimStatus),
        enum_check("counterparty_role", CounterpartyRole),
        enum_check("root_cause", RootCause, nullable=True),
        CheckConstraint(
            "direction = 'filed' OR kind NOT IN ('transit_damage', 'credit_insurance')",
            name="filed_only_kinds",
        ),
        CheckConstraint("currency ~ '^[A-Z]{3}$'", name="currency_format"),
        CheckConstraint(
            "counterparty_country IS NULL OR counterparty_country ~ '^[A-Z]{2}$'",
            name="counterparty_country_format",
        ),
        CheckConstraint("claimed_amount > 0", name="claimed_positive"),
        CheckConstraint(
            "assessed_amount IS NULL OR assessed_amount >= 0", name="assessed_not_negative"
        ),
        CheckConstraint("agreed_amount IS NULL OR agreed_amount >= 0", name="agreed_not_negative"),
        CheckConstraint("fx_rate IS NULL OR fx_rate > 0", name="fx_rate_positive"),
        CheckConstraint(
            "quantity_affected IS NULL OR quantity_affected > 0", name="quantity_positive"
        ),
        CheckConstraint(
            "(quantity_affected IS NULL) = (quantity_unit IS NULL)", name="quantity_has_unit"
        ),
        CheckConstraint(
            "status <> 'rejected' OR rejection_reason IS NOT NULL", name="rejected_has_reason"
        ),
        CheckConstraint(
            "status <> 'withdrawn' OR withdrawal_reason IS NOT NULL", name="withdrawn_has_reason"
        ),
        Index("ix_claims_status", "tenant_id", "status", "created_at"),
        Index("ix_claims_created", "tenant_id", "created_at", "id"),
        Index("ix_claims_policy", "tenant_id", "policy_id"),
    )

    # CLM/26-27/0001, from the `claim` series at creation.
    ref: Mapped[str] = mapped_column(String(32))
    kind: Mapped[str] = mapped_column(String(24))
    direction: Mapped[str] = mapped_column(String(8))
    status: Mapped[str] = mapped_column(String(16), default=ClaimStatus.DRAFT)
    title: Mapped[str] = mapped_column(String(200))
    # Who the claim is with: a party (name and country come from it) or a name typed in.
    counterparty_party_id: Mapped[uuid.UUID | None] = mapped_column(
        ForeignKey("parties.id", ondelete="RESTRICT"), default=None, index=True
    )
    counterparty_name: Mapped[str] = mapped_column(String(300))
    counterparty_country: Mapped[str | None] = mapped_column(String(2), default=None)
    counterparty_role: Mapped[str] = mapped_column(String(16))
    # The trade it belongs to.
    shipment_id: Mapped[uuid.UUID | None] = mapped_column(
        ForeignKey("shipments.id", ondelete="RESTRICT"), default=None, index=True
    )
    sales_order_id: Mapped[uuid.UUID | None] = mapped_column(
        ForeignKey("sales_orders.id", ondelete="RESTRICT"), default=None, index=True
    )
    invoice_id: Mapped[uuid.UUID | None] = mapped_column(
        ForeignKey("invoices.id", ondelete="RESTRICT"), default=None, index=True
    )
    # An insurance policy (ADR 0354); no foreign key yet, checked by the service.
    policy_id: Mapped[uuid.UUID | None] = mapped_column(default=None)
    # One currency per claim (422 `claim_currency`).
    currency: Mapped[str] = mapped_column(String(3))
    claimed_amount: Mapped[Decimal] = mapped_column()
    assessed_amount: Mapped[Decimal | None] = mapped_column(default=None)
    agreed_amount: Mapped[Decimal | None] = mapped_column(default=None)
    # 1 `currency` = `fx_rate` base currency (entered, or the workspace FX rule at creation).
    fx_rate: Mapped[Decimal | None] = mapped_column(Rate6, default=None)
    incident_date: Mapped[date | None] = mapped_column(Date, default=None)
    discovered_on: Mapped[date | None] = mapped_column(Date, default=None)
    notified_on: Mapped[date | None] = mapped_column(Date, default=None)
    # Credit insurance: the unpaid invoice's original due date.
    due_date: Mapped[date | None] = mapped_column(Date, default=None)
    # Discovery + notice days (computed); the suit deadline is entered by a person.
    notice_due_on: Mapped[date | None] = mapped_column(Date, default=None)
    suit_due_on: Mapped[date | None] = mapped_column(Date, default=None)
    description: Mapped[str | None] = mapped_column(Text, default=None)
    quantity_affected: Mapped[Decimal | None] = mapped_column(default=None)
    quantity_unit: Mapped[str | None] = mapped_column(String(16), default=None)
    root_cause: Mapped[str | None] = mapped_column(String(24), default=None)
    corrective_action: Mapped[str | None] = mapped_column(Text, default=None)
    # Validated by `ClaimSurvey` (schemas/claim.py).
    survey: Mapped[dict[str, Any] | None] = mapped_column(JSONB, default=None)
    owner_id: Mapped[uuid.UUID | None] = mapped_column(
        ForeignKey("users.id", ondelete="RESTRICT"), default=None, index=True
    )
    rejection_reason: Mapped[str | None] = mapped_column(String(500), default=None)
    withdrawal_reason: Mapped[str | None] = mapped_column(String(500), default=None)


class ClaimEvent(UUIDPrimaryKeyMixin, TenantMixin, Base):
    """One line of a claim's timeline: created, a status move (with its reason), an edit."""

    __tablename__ = "claim_events"
    __table_args__ = (
        enum_check("kind", ClaimEventKind),
        enum_check("from_status", ClaimStatus, nullable=True),
        enum_check("to_status", ClaimStatus, nullable=True),
        Index("ix_claim_events_claim", "tenant_id", "claim_id", "at"),
    )

    claim_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("claims.id", ondelete="RESTRICT"))
    at: Mapped[datetime] = mapped_column(server_default=func.now())
    by: Mapped[uuid.UUID | None] = mapped_column(default=None)
    kind: Mapped[str] = mapped_column(String(16))
    from_status: Mapped[str | None] = mapped_column(String(16), default=None)
    to_status: Mapped[str | None] = mapped_column(String(16), default=None)
    text: Mapped[str | None] = mapped_column(Text, default=None)


# --- #322 claim evidence
class ClaimEvidence(UUIDPrimaryKeyMixin, TenantMixin, Base):
    """A document attached to a claim with its kind and a note. Removing it deletes only this
    link: the document stays (it may be used elsewhere)."""

    __tablename__ = "claim_evidence"
    __table_args__ = (
        enum_check("kind", ClaimEvidenceKind),
        UniqueConstraint("claim_id", "document_id", name="uq_claim_evidence_claim_document"),
        Index("ix_claim_evidence_claim", "tenant_id", "claim_id"),
    )

    claim_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("claims.id", ondelete="RESTRICT"))
    document_id: Mapped[uuid.UUID] = mapped_column(
        ForeignKey("documents.id", ondelete="RESTRICT"), index=True
    )
    kind: Mapped[str] = mapped_column(String(24))
    note: Mapped[str | None] = mapped_column(String(500), default=None)
    created_at: Mapped[datetime] = mapped_column(server_default=func.now())
    created_by: Mapped[uuid.UUID | None] = mapped_column(default=None)


# --- end #322
