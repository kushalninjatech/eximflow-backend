"""What a bank agreed to deduct from an inward remittance on one company bank account (#672,
SET-04): flat and/or percent of the remitted sum with a minimum and maximum, plus tax, in one
currency, from a date. Money at risk compares it with the charges recorded on receipts.

Tariffs are immutable: a change is a newer row (a later `effective_from`); archiving withdraws one.
`entity_id` is the bank account's (trigger `trg_bank_charge_tariffs_entity`, ADR 0130)."""

from __future__ import annotations

import uuid
from datetime import date
from decimal import Decimal

from sqlalchemy import CheckConstraint, Date, ForeignKey, Index, Numeric, String, Text, text
from sqlalchemy.orm import Mapped, mapped_column

from app.db.base import (
    ArchiveMixin,
    AuditMixin,
    Base,
    TenantMixin,
    TimestampMixin,
    UUIDPrimaryKeyMixin,
    VersionMixin,
)
from app.db.entities import EntityScopedMixin


class BankChargeTariff(
    EntityScopedMixin,
    UUIDPrimaryKeyMixin,
    TenantMixin,
    TimestampMixin,
    AuditMixin,
    ArchiveMixin,
    VersionMixin,
    Base,
):
    __tablename__ = "bank_charge_tariffs"
    __table_args__ = (
        Index(
            "uq_bank_charge_tariffs_account_currency_from",
            "tenant_id",
            "bank_account_id",
            "currency",
            "effective_from",
            unique=True,
            postgresql_where=text("archived_at IS NULL"),
        ),
        CheckConstraint("currency ~ '^[A-Z]{3}$'", name="currency_format"),
        CheckConstraint("flat_amount >= 0", name="flat_amount_non_negative"),
        CheckConstraint(
            "percent IS NULL OR (percent >= 0 AND percent <= 100)", name="percent_range"
        ),
        CheckConstraint("min_amount IS NULL OR min_amount >= 0", name="min_amount_non_negative"),
        CheckConstraint("max_amount IS NULL OR max_amount >= 0", name="max_amount_non_negative"),
        CheckConstraint(
            "min_amount IS NULL OR max_amount IS NULL OR min_amount <= max_amount",
            name="min_not_above_max",
        ),
        CheckConstraint("tax_percent >= 0 AND tax_percent <= 100", name="tax_percent_range"),
    )

    bank_account_id: Mapped[uuid.UUID] = mapped_column(
        ForeignKey("company_bank_accounts.id", ondelete="RESTRICT"), index=True
    )
    currency: Mapped[str] = mapped_column(String(3))
    flat_amount: Mapped[Decimal] = mapped_column(default=Decimal(0), server_default=text("0"))
    percent: Mapped[Decimal | None] = mapped_column(Numeric(7, 4), default=None)
    min_amount: Mapped[Decimal | None] = mapped_column(default=None)
    max_amount: Mapped[Decimal | None] = mapped_column(default=None)
    tax_percent: Mapped[Decimal] = mapped_column(
        Numeric(5, 2), default=Decimal(0), server_default=text("0")
    )
    effective_from: Mapped[date] = mapped_column(Date)
    notes: Mapped[str | None] = mapped_column(Text, default=None)
