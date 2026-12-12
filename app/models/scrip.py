"""Duty-credit scrips (ADR 0377): credit an incentive programme pays as a transferable scrip (India's
RoDTEP and RoSCTL e-scrips), what it came from (credited incentive claims), and what became of it
(used against an import's duty, or sold to another trader). Record only: EximFlow never talks to
ICEGATE.

Amounts are NUMERIC(18,4) in the scrip's currency. `balance_amount` is always
`face_value - utilised_amount - transferred_amount` (a CHECK keeps it so). All three tables are
tenant data under forced RLS (migration 0468).
"""

from __future__ import annotations

import uuid
from datetime import date, datetime
from decimal import Decimal
from enum import StrEnum

from sqlalchemy import CheckConstraint, Date, ForeignKey, Index, String, Text, func, text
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


class ScripStatus(StrEnum):
    ACTIVE = "active"
    PARTLY_USED = "partly_used"
    # Balance 0, the last movement a utilisation.
    USED = "used"
    # Balance 0, the last movement a transfer of the whole remaining balance.
    TRANSFERRED = "transferred"
    # Reached `expires_on` with a balance: the rest lapsed.
    EXPIRED = "expired"


class ScripMovementKind(StrEnum):
    UTILISE = "utilise"
    TRANSFER = "transfer"


# --- #868 scrip sale


class ScripSalePaymentStatus(StrEnum):
    UNPAID = "unpaid"
    PART_PAID = "part_paid"
    PAID = "paid"
    # Transfers recorded before #868: #315 kept the price as "received", with no date.
    NOT_TRACKED = "not_tracked"


OPEN_SALE_PAYMENT_STATUSES = frozenset(
    {ScripSalePaymentStatus.UNPAID, ScripSalePaymentStatus.PART_PAID}
)
# --- end #868

# Nothing is left to move.
CLOSED_SCRIP_STATUSES = frozenset({ScripStatus.USED, ScripStatus.TRANSFERRED})
# A reminder before expiry still makes sense.
OPEN_SCRIP_STATUSES = frozenset({ScripStatus.ACTIVE, ScripStatus.PARTLY_USED})

SCRIP_SUBJECT = "scrip"
SCRIP_EXPIRY_TIMER = "scrip.expiry"
# Reminders this many days before `expires_on`; 0 is the expiry itself.
SCRIP_REMINDER_DAYS = (60, 15)
SCRIP_EXPIRY_OFFSETS = (*SCRIP_REMINDER_DAYS, 0)


def scrip_timer_key(scrip_id: uuid.UUID, days_before: int) -> str:
    return f"scrip:{scrip_id}:expiry:{days_before}"


class Scrip(
    UUIDPrimaryKeyMixin,
    TenantMixin,
    TimestampMixin,
    AuditMixin,
    ArchiveMixin,
    VersionMixin,
    Base,
):
    """One scrip: the authority's number, under one programme of the workspace's pack."""

    __tablename__ = "scrips"
    __table_args__ = (
        # The scrip number is the authority's: unique per programme among live scrips.
        Index(
            "uq_scrips_tenant_programme_number",
            "tenant_id",
            "programme_code",
            "number",
            unique=True,
            postgresql_where=text("archived_at IS NULL"),
        ),
        enum_check("status", ScripStatus),
        CheckConstraint("currency ~ '^[A-Z]{3}$'", name="currency_format"),
        CheckConstraint("programme_code ~ '^[A-Z][A-Z0-9_]{1,47}$'", name="programme_format"),
        CheckConstraint("face_value > 0", name="face_value_positive"),
        CheckConstraint("utilised_amount >= 0", name="utilised_not_negative"),
        CheckConstraint("transferred_amount >= 0", name="transferred_not_negative"),
        CheckConstraint("balance_amount >= 0", name="balance_not_negative"),
        CheckConstraint(
            "balance_amount = face_value - utilised_amount - transferred_amount",
            name="balance_adds_up",
        ),
        CheckConstraint("expires_on > issued_on", name="expires_after_issue"),
        Index("ix_scrips_status", "tenant_id", "status", "expires_on"),
        Index("ix_scrips_expiry", "tenant_id", "expires_on", "created_at"),
    )

    number: Mapped[str] = mapped_column(String(64))
    pack_code: Mapped[str] = mapped_column(String(8))
    programme_code: Mapped[str] = mapped_column(String(48))
    currency: Mapped[str] = mapped_column(String(3))
    face_value: Mapped[Decimal] = mapped_column()
    issued_on: Mapped[date] = mapped_column(Date)
    expires_on: Mapped[date] = mapped_column(Date)
    utilised_amount: Mapped[Decimal] = mapped_column(default=Decimal(0), server_default=text("0"))
    transferred_amount: Mapped[Decimal] = mapped_column(
        default=Decimal(0), server_default=text("0")
    )
    balance_amount: Mapped[Decimal] = mapped_column()
    status: Mapped[str] = mapped_column(String(16), default=ScripStatus.ACTIVE)
    notes: Mapped[str | None] = mapped_column(Text, default=None)


class ScripIncentiveLink(TenantMixin, Base):
    """A credited incentive claim the scrip came from (several claims can make one scrip, and
    an authority can split one claim's credit over several scrips)."""

    __tablename__ = "scrip_incentive_links"
    __table_args__ = (Index("ix_scrip_incentive_links_incentive", "tenant_id", "incentive_id"),)

    scrip_id: Mapped[uuid.UUID] = mapped_column(
        ForeignKey("scrips.id", ondelete="CASCADE"), primary_key=True
    )
    incentive_id: Mapped[uuid.UUID] = mapped_column(
        ForeignKey("incentive_claims.id", ondelete="RESTRICT"), primary_key=True
    )


class ScripMovement(UUIDPrimaryKeyMixin, TenantMixin, Base):
    """Credit leaving the scrip: used against an import's duty (`utilise`, with the bill of entry)
    or sold to another trader (`transfer`, with the buyer and the price received). A mistaken
    entry is reversed with a reason, never deleted."""

    __tablename__ = "scrip_movements"
    __table_args__ = (
        enum_check("kind", ScripMovementKind),
        CheckConstraint("amount > 0", name="amount_positive"),
        CheckConstraint("price IS NULL OR price >= 0", name="price_not_negative"),
        CheckConstraint(
            "kind <> 'utilise' OR (reference IS NOT NULL AND counterparty IS NULL"
            " AND price IS NULL)",
            name="utilise_complete",
        ),
        CheckConstraint(
            "kind <> 'transfer' OR (counterparty IS NOT NULL AND price IS NOT NULL"
            " AND customs_declaration_id IS NULL)",
            name="transfer_complete",
        ),
        CheckConstraint(
            "(reversed_at IS NULL) = (reversal_reason IS NULL)", name="reversal_has_reason"
        ),
        # --- #868 scrip sale
        enum_check("payment_status", ScripSalePaymentStatus, nullable=True),
        CheckConstraint(
            "kind <> 'transfer' OR payment_status = 'not_tracked'"
            " OR (payment_status IS NOT NULL AND payment_due_on IS NOT NULL)",
            name="sale_payment_complete",
        ),
        CheckConstraint(
            "kind <> 'utilise' OR (payment_status IS NULL AND buyer_party_id IS NULL"
            " AND payment_due_on IS NULL AND received_amount = 0)",
            name="utilise_has_no_sale",
        ),
        CheckConstraint(
            "received_amount >= 0 AND (price IS NULL OR received_amount <= price)",
            name="received_within_price",
        ),
        Index("ix_scrip_movements_buyer", "tenant_id", "buyer_party_id"),
        Index("ix_scrip_movements_sale_due", "tenant_id", "payment_status", "payment_due_on"),
        # --- end #868
        Index("ix_scrip_movements_scrip", "tenant_id", "scrip_id", "created_at"),
    )

    scrip_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("scrips.id", ondelete="RESTRICT"))
    kind: Mapped[str] = mapped_column(String(16))
    amount: Mapped[Decimal] = mapped_column()
    on: Mapped[date] = mapped_column(Date)
    # Utilise: the bill of entry (or other import declaration) number.
    reference: Mapped[str | None] = mapped_column(String(64), default=None)
    customs_declaration_id: Mapped[uuid.UUID | None] = mapped_column(
        ForeignKey("customs_declarations.id", ondelete="RESTRICT"), default=None, index=True
    )
    # Transfer: who bought the scrip, and the price received (in the scrip's currency).
    counterparty: Mapped[str | None] = mapped_column(String(200), default=None)
    price: Mapped[Decimal | None] = mapped_column(default=None)
    created_at: Mapped[datetime] = mapped_column(server_default=func.now())
    created_by: Mapped[uuid.UUID | None] = mapped_column(default=None)
    reversed_at: Mapped[datetime | None] = mapped_column(default=None)
    reversal_reason: Mapped[str | None] = mapped_column(String(500), default=None)
    # --- #868 scrip sale: a transfer is a sale; these say who bought it and what was paid.
    buyer_party_id: Mapped[uuid.UUID | None] = mapped_column(
        ForeignKey("parties.id", ondelete="RESTRICT"), default=None
    )
    payment_due_on: Mapped[date | None] = mapped_column(Date, default=None)
    # Sum of the live receipts (recomputed, never incremented in place).
    received_amount: Mapped[Decimal] = mapped_column(default=Decimal(0), server_default=text("0"))
    payment_status: Mapped[str | None] = mapped_column(String(16), default=None)
    # --- end #868


class ScripSaleReceipt(UUIDPrimaryKeyMixin, TenantMixin, Base):
    """Money received for a scrip sale (a `transfer` movement), optionally matched to a bank
    receipt in Payments. A sale can be paid in parts. A receipt entered by mistake is reversed
    with a reason, never deleted."""

    __tablename__ = "scrip_sale_receipts"
    __table_args__ = (
        CheckConstraint("amount > 0", name="amount_positive"),
        CheckConstraint(
            "(reversed_at IS NULL) = (reversal_reason IS NULL)", name="reversal_has_reason"
        ),
        Index("ix_scrip_sale_receipts_movement", "tenant_id", "movement_id", "created_at"),
    )

    scrip_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("scrips.id", ondelete="RESTRICT"))
    movement_id: Mapped[uuid.UUID] = mapped_column(
        ForeignKey("scrip_movements.id", ondelete="RESTRICT")
    )
    amount: Mapped[Decimal] = mapped_column()
    received_on: Mapped[date] = mapped_column(Date)
    payment_id: Mapped[uuid.UUID | None] = mapped_column(
        ForeignKey("payments_received.id", ondelete="RESTRICT"), default=None, index=True
    )
    # The bank reference (UTR), free text.
    reference: Mapped[str | None] = mapped_column(String(120), default=None)
    created_at: Mapped[datetime] = mapped_column(server_default=func.now())
    created_by: Mapped[uuid.UUID | None] = mapped_column(default=None)
    reversed_at: Mapped[datetime | None] = mapped_column(default=None)
    reversal_reason: Mapped[str | None] = mapped_column(String(500), default=None)
    # --- end #868
