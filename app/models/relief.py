"""Duty-relief authorisation ledgers (ADR 0376, `/licences`).

An authorisation (India Advance Authorisation or EPCG, an EU inward processing authorisation,
Mexico's IMMEX programme...) names a pack's relief programme (`kind=relief`, ADR 0126). Its items
are the import entitlements; its links are what debits them (imports) and what discharges the
obligation (exports). Usage is derived from the links, never typed. Values are NUMERIC(18,4) in
the authorisation's currency; link quantities are stored in the item's unit. All three tables are
tenant data under forced RLS (migration 0466).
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


class ReliefStatus(StrEnum):
    ACTIVE = "active"
    OBLIGATION_FULFILLED = "obligation_fulfilled"
    CLOSURE_APPLIED = "closure_applied"
    CLOSED = "closed"
    # Import validity passed with the obligation open (set by the expiry timers, next ticket).
    EXPIRED = "expired"


class ReliefLinkKind(StrEnum):
    IMPORT = "import"  # debits an item's entitlement
    EXPORT = "export"  # discharges the export obligation


class ReliefLinkSource(StrEnum):
    MANUAL = "manual"  # a person typed it
    CLAIM = "claim"  # follows a relief claim (the incentive service's ledger hook)
    DECLARATION = "declaration"  # from a customs declaration in EximFlow (next ticket)


class ReliefAuthorisation(
    UUIDPrimaryKeyMixin,
    TenantMixin,
    TimestampMixin,
    AuditMixin,
    ArchiveMixin,
    VersionMixin,
    Base,
):
    """An authorisation under a pack's relief programme: entitlements in, obligation out."""

    __tablename__ = "relief_authorisations"
    __table_args__ = (
        Index(
            "uq_relief_authorisations_number",
            "tenant_id",
            "pack_code",
            "programme_code",
            "number",
            unique=True,
            postgresql_where=text("archived_at IS NULL"),
        ),
        Index("ix_relief_authorisations_status", "tenant_id", "status", "obligation_due_on"),
        enum_check("status", ReliefStatus),
        CheckConstraint("currency ~ '^[A-Z]{3}$'", name="currency_format"),
        CheckConstraint("programme_code ~ '^[A-Z][A-Z0-9_]{1,47}$'", name="programme_format"),
        CheckConstraint("duty_saved >= 0", name="duty_saved_non_negative"),
        CheckConstraint("eo_required_value >= 0", name="eo_required_non_negative"),
        CheckConstraint("import_valid_until >= issued_on", name="import_valid_after_issue"),
        CheckConstraint("obligation_due_on >= issued_on", name="obligation_after_issue"),
    )

    # The authority's number (DGFT's authorisation number, the customs authorisation reference).
    number: Mapped[str] = mapped_column(String(64))
    pack_code: Mapped[str] = mapped_column(String(8))
    programme_code: Mapped[str] = mapped_column(String(48))
    issued_on: Mapped[date] = mapped_column(Date)
    import_valid_until: Mapped[date] = mapped_column(Date)
    obligation_due_on: Mapped[date] = mapped_column(Date)
    currency: Mapped[str] = mapped_column(String(3))
    duty_saved: Mapped[Decimal] = mapped_column()
    eo_required_value: Mapped[Decimal] = mapped_column()
    status: Mapped[str] = mapped_column(String(24), default=ReliefStatus.ACTIVE)
    # The closing reference (India: the EODC number) and its date.
    closing_ref: Mapped[str | None] = mapped_column(String(64), default=None)
    closed_on: Mapped[date | None] = mapped_column(Date, default=None)
    notes: Mapped[str | None] = mapped_column(Text, default=None)


class ReliefAuthorisationItem(UUIDPrimaryKeyMixin, TenantMixin, Base):
    """An import entitlement: what may come in duty-free, by quantity (optional) and value."""

    __tablename__ = "relief_authorisation_items"
    __table_args__ = (
        Index(
            "uq_relief_authorisation_items_line",
            "tenant_id",
            "authorisation_id",
            "line_no",
            unique=True,
        ),
        CheckConstraint("line_no >= 1", name="line_no_positive"),
        CheckConstraint(
            "allowed_quantity IS NULL OR allowed_quantity > 0", name="allowed_quantity_positive"
        ),
        CheckConstraint("allowed_value >= 0", name="allowed_value_non_negative"),
    )

    authorisation_id: Mapped[uuid.UUID] = mapped_column(
        ForeignKey("relief_authorisations.id", ondelete="RESTRICT")
    )
    line_no: Mapped[int] = mapped_column()
    description: Mapped[str] = mapped_column(String(500))
    hs_code: Mapped[str | None] = mapped_column(String(16), default=None)
    # UN/ECE Rec 20 unit code (KGM, MTQ, C62...).
    unit: Mapped[str] = mapped_column(String(3))
    # NULL for value-only entitlements.
    allowed_quantity: Mapped[Decimal | None] = mapped_column(default=None)
    allowed_value: Mapped[Decimal] = mapped_column()


class ReliefAuthorisationLink(UUIDPrimaryKeyMixin, TenantMixin, Base):
    """One declaration line against an authorisation: an import debiting an item, or an export
    discharging the obligation. Claim links (`source=claim`) follow their relief claim."""

    __tablename__ = "relief_authorisation_links"
    __table_args__ = (
        Index(
            "uq_relief_authorisation_links_claim",
            "authorisation_id",
            "claim_id",
            unique=True,
            postgresql_where=text("claim_id IS NOT NULL"),
        ),
        Index(
            "ix_relief_authorisation_links_authorisation",
            "tenant_id",
            "authorisation_id",
            "document_date",
        ),
        enum_check("kind", ReliefLinkKind),
        enum_check("source", ReliefLinkSource),
        CheckConstraint("line_no >= 0", name="line_no_non_negative"),
        CheckConstraint("quantity IS NULL OR quantity > 0", name="quantity_positive"),
        CheckConstraint("(quantity IS NULL) = (unit IS NULL)", name="quantity_has_unit"),
        CheckConstraint("value >= 0", name="value_non_negative"),
        CheckConstraint("(source = 'claim') = (claim_id IS NOT NULL)", name="claim_source"),
    )

    authorisation_id: Mapped[uuid.UUID] = mapped_column(
        ForeignKey("relief_authorisations.id", ondelete="RESTRICT")
    )
    kind: Mapped[str] = mapped_column(String(8))
    source: Mapped[str] = mapped_column(String(16), default=ReliefLinkSource.MANUAL)
    claim_id: Mapped[uuid.UUID | None] = mapped_column(
        ForeignKey("incentive_claims.id", ondelete="RESTRICT"), default=None, index=True
    )
    customs_declaration_id: Mapped[uuid.UUID | None] = mapped_column(
        ForeignKey("customs_declarations.id", ondelete="RESTRICT"), default=None, index=True
    )
    # The bill of entry / import declaration, or the export declaration (shipping bill).
    document_ref: Mapped[str] = mapped_column(String(64))
    document_date: Mapped[date] = mapped_column(Date)
    # The declaration line; 0 for a claim link, which covers the whole declaration.
    line_no: Mapped[int] = mapped_column()
    item_id: Mapped[uuid.UUID | None] = mapped_column(
        ForeignKey("relief_authorisation_items.id", ondelete="RESTRICT"), default=None, index=True
    )
    # In the item's unit for imports (converted on the way in); as given for exports.
    quantity: Mapped[Decimal | None] = mapped_column(default=None)
    unit: Mapped[str | None] = mapped_column(String(3), default=None)
    # In the authorisation's currency.
    value: Mapped[Decimal] = mapped_column()
    created_at: Mapped[datetime] = mapped_column(server_default=func.now())
    created_by: Mapped[uuid.UUID | None] = mapped_column(default=None)
