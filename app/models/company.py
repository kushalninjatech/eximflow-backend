"""The company behind a workspace: registrations, its own bank accounts, payment terms and the
approval-limit settings (phase C0, ADR 0078/0079).

Bank-account fields are encrypted at rest (ADR 0067) by the ORM events in
`app/db/field_encryption.py`; the encrypted columns are `Text` because ciphertext is long. Records
are archived, never deleted (`ArchiveMixin`, ADR 0074).
"""

from __future__ import annotations

import uuid
from datetime import date
from decimal import Decimal
from typing import Any

from sqlalchemy import CheckConstraint, Date, ForeignKey, Index, Numeric, String, Text, text
from sqlalchemy.dialects.postgresql import JSONB
from sqlalchemy.orm import Mapped, mapped_column

from app.core.access_constants import BankAccountKind
from app.core.refund_account_constants import RefundAccountStatus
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

# Encrypted bank-detail columns shared by company and party bank accounts (ADR 0067/0079).
BANK_SECRET_COLUMNS: tuple[str, ...] = (
    "account_holder",
    "bank_name",
    "bank_address",
    "account_number",
    "iban",
    "swift_bic",
    "routing_code",
    "intermediary_bank",
    "intermediary_swift",
)


class _BankDetails:
    """Columns every bank account has. Everything that identifies the account is encrypted."""

    label: Mapped[str] = mapped_column(String(120))
    currency: Mapped[str] = mapped_column(String(3))
    # The bank's country (ISO alpha-2).
    country: Mapped[str] = mapped_column(String(2))
    # Encrypted (ADR 0067): the beneficiary name and every bank identifier.
    account_holder: Mapped[str] = mapped_column(Text)
    bank_name: Mapped[str] = mapped_column(Text)
    bank_address: Mapped[str | None] = mapped_column(Text, default=None)
    account_number: Mapped[str | None] = mapped_column(Text, default=None)
    iban: Mapped[str | None] = mapped_column(Text, default=None)
    swift_bic: Mapped[str | None] = mapped_column(Text, default=None)
    # Domestic routing code (IFSC, ABA, sort code, BSB...); its kind in `routing_type`.
    routing_code: Mapped[str | None] = mapped_column(Text, default=None)
    routing_type: Mapped[str | None] = mapped_column(String(16), default=None)
    intermediary_bank: Mapped[str | None] = mapped_column(Text, default=None)
    intermediary_swift: Mapped[str | None] = mapped_column(Text, default=None)
    is_default: Mapped[bool] = mapped_column(default=False)


class CompanyRegistration(
    EntityScopedMixin,
    UUIDPrimaryKeyMixin,
    TenantMixin,
    TimestampMixin,
    AuditMixin,
    ArchiveMixin,
    VersionMixin,
    Base,
):
    """A registration the company holds (IEC, GSTIN, AD code, LUT, RCMC, AEO, VAT, EORI...).
    The number is validated by the pack of `country` (ADR 0078)."""

    __tablename__ = "company_registrations"
    __table_args__ = (
        CheckConstraint(
            "valid_to IS NULL OR valid_from IS NULL OR valid_to >= valid_from",
            name="validity_order",
        ),
        Index(
            "uq_company_registrations_number",
            "tenant_id",
            "country",
            "type_code",
            "number",
            unique=True,
            postgresql_where=text("archived_at IS NULL"),
        ),
        Index("ix_company_registrations_valid_to", "tenant_id", "valid_to"),
        Index(
            "uq_company_registrations_primary",
            "entity_id",
            "country",
            "type_code",
            unique=True,
            postgresql_where=text("is_primary AND archived_at IS NULL"),
        ),
    )

    country: Mapped[str] = mapped_column(String(2))
    type_code: Mapped[str] = mapped_column(String(32))
    # Normalised by the pack validator.
    number: Mapped[str] = mapped_column(String(64))
    issuer: Mapped[str | None] = mapped_column(String(200), default=None)
    # Where it applies (an AD code's port, a GSTIN's state); free text.
    scope: Mapped[str | None] = mapped_column(String(200), default=None)
    valid_from: Mapped[date | None] = mapped_column(Date, default=None)
    valid_to: Mapped[date | None] = mapped_column(Date, default=None)
    # The certificate on file.
    document_id: Mapped[uuid.UUID | None] = mapped_column(
        ForeignKey("documents.id", ondelete="SET NULL"), default=None
    )
    print_on_documents: Mapped[bool] = mapped_column(default=False)
    # The entity's primary registration of its type (one per entity, country and type): the GSTIN
    # a service bill without a purchase order belongs to (#921).
    is_primary: Mapped[bool] = mapped_column(default=False, server_default=text("false"))
    notes: Mapped[str | None] = mapped_column(Text, default=None)
    # The branch, plant or warehouse it belongs to (a GSTIN per state), else the whole entity
    # (ADR 0130 §6).
    location_id: Mapped[uuid.UUID | None] = mapped_column(
        ForeignKey("locations.id", ondelete="RESTRICT"), default=None, index=True
    )


class CompanyBankAccount(
    EntityScopedMixin,
    _BankDetails,
    UUIDPrimaryKeyMixin,
    TenantMixin,
    TimestampMixin,
    AuditMixin,
    ArchiveMixin,
    VersionMixin,
    Base,
):
    """The company's own accounts (current, EEFC...). The default account of a currency prints on
    proforma invoices and invoices in that currency and receives payments recorded in it."""

    __tablename__ = "company_bank_accounts"
    __table_args__ = (
        enum_check("kind", BankAccountKind),
        # --- #880 refund account
        enum_check("refund_account_status", RefundAccountStatus),
        # --- end #880
        # One default account per entity and currency (ADR 0130 §1).
        Index(
            "uq_company_bank_accounts_default",
            "tenant_id",
            "entity_id",
            "currency",
            unique=True,
            postgresql_where=text("is_default AND archived_at IS NULL"),
        ),
    )

    kind: Mapped[str] = mapped_column(String(16), default=BankAccountKind.CURRENT)
    # India: the AD code registered with customs for this account (encrypted with the rest).
    ad_code: Mapped[str | None] = mapped_column(Text, default=None)
    # --- #880 refund account: what a person saw on the authority's portal (IN: ICEGATE / PFMS);
    # not identifying fields, so neither encrypted nor masked.
    refund_account_status: Mapped[str] = mapped_column(
        String(16),
        default=RefundAccountStatus.NONE.value,
        server_default=RefundAccountStatus.NONE.value,
    )
    refund_account_checked_on: Mapped[date | None] = mapped_column(Date, default=None)
    refund_account_note: Mapped[str | None] = mapped_column(String(500), default=None)
    # --- end #880

    # --- #883 bank advice chase
    # The bank party behind the account (role `bank`): who the Collections desk asks for the
    # inward remittance document of a payment received into it. Not an identifying field.
    bank_party_id: Mapped[uuid.UUID | None] = mapped_column(
        ForeignKey("parties.id", ondelete="RESTRICT"), default=None, index=True
    )
    # --- end #883

    # --- #266 statement column rules
    # How this account's bank writes its CSV export (`StatementCsvRule`); null = guess by headers.
    statement_csv_rule: Mapped[dict[str, Any] | None] = mapped_column(JSONB, default=None)
    # --- end #266


class PaymentTerm(
    UUIDPrimaryKeyMixin, TenantMixin, TimestampMixin, AuditMixin, ArchiveMixin, VersionMixin, Base
):
    """A reusable, structured payment term ("30% advance, 70% against BL copy"). Transactions
    keep the id and a snapshot, so editing the catalogue never rewrites a sent quotation."""

    __tablename__ = "payment_terms"
    __table_args__ = (
        Index(
            "uq_payment_terms_name",
            "tenant_id",
            "name",
            unique=True,
            postgresql_where=text("archived_at IS NULL"),
        ),
    )

    name: Mapped[str] = mapped_column(String(120))
    # [{"kind": "advance", "percent": "30", "days": null, "trigger": "order", ...}]
    components: Mapped[list[dict[str, Any]]] = mapped_column(JSONB, default=list)
    # Generated from the components unless the person wrote their own wording.
    description: Mapped[str] = mapped_column(String(500))


class ApprovalLimitSettings(
    UUIDPrimaryKeyMixin, TenantMixin, TimestampMixin, AuditMixin, VersionMixin, Base
):
    """Approval limits by role, the quotation margin floor and the payment threshold (SET-08).
    One row per tenant, created on first write."""

    __tablename__ = "approval_limit_settings"
    __table_args__ = (
        Index("uq_approval_limit_settings_tenant", "tenant_id", unique=True),
        CheckConstraint(
            "margin_floor_pct IS NULL OR (margin_floor_pct >= -100 AND margin_floor_pct <= 100)",
            name="margin_floor_range",
        ),
        CheckConstraint(
            "(payment_threshold_amount IS NULL) = (payment_threshold_currency IS NULL)",
            name="payment_threshold_has_currency",
        ),
        CheckConstraint(
            "payment_threshold_amount IS NULL OR payment_threshold_amount >= 0",
            name="payment_threshold_non_negative",
        ),
    )

    # [{"role": "finance", "amount": "50000.0000", "currency": "USD"}]
    role_limits: Mapped[list[dict[str, Any]]] = mapped_column(JSONB, default=list)
    margin_floor_pct: Mapped[Decimal | None] = mapped_column(Numeric(7, 4), default=None)
    payment_threshold_amount: Mapped[Decimal | None] = mapped_column(default=None)
    payment_threshold_currency: Mapped[str | None] = mapped_column(String(3), default=None)
