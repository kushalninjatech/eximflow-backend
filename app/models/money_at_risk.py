"""Money at risk over time (#661, ADR 0701): one row per item the nightly snapshot has seen, so the
money that was flagged and later came in can be counted (`recovered`). Items themselves are
computed on read from existing records; this table is bookkeeping only."""

from __future__ import annotations

import uuid
from datetime import date, datetime
from decimal import Decimal

from sqlalchemy import CheckConstraint, Date, Index, String
from sqlalchemy.orm import Mapped, mapped_column

from app.core.money_at_risk_constants import MoneyAtRiskKind, MoneyAtRiskResolution
from app.db.base import Base, TenantMixin, TimestampMixin, UUIDPrimaryKeyMixin, enum_check


class MoneyAtRiskItem(UUIDPrimaryKeyMixin, TenantMixin, TimestampMixin, Base):
    __tablename__ = "money_at_risk_items"
    __table_args__ = (
        Index("uq_money_at_risk_items_key", "tenant_id", "item_key", unique=True),
        Index("ix_money_at_risk_items_resolved", "tenant_id", "resolution", "resolved_on"),
        enum_check("kind", MoneyAtRiskKind),
        enum_check("resolution", MoneyAtRiskResolution, nullable=True),
        CheckConstraint("currency ~ '^[A-Z]{3}$'", name="currency_format"),
        CheckConstraint("first_amount >= 0", name="first_amount_not_negative"),
        CheckConstraint("last_amount >= 0", name="last_amount_not_negative"),
        CheckConstraint("(resolved_on IS NULL) = (resolution IS NULL)", name="resolution_dated"),
        CheckConstraint(
            "resolution = 'recovered' OR recovered_amount IS NULL", name="recovered_amount_only"
        ),
        # --- #671 AI layer
        CheckConstraint("ai_rank >= 1", name="ai_rank_positive"),
    )

    item_key: Mapped[str] = mapped_column(String(130))
    kind: Mapped[str] = mapped_column(String(32))
    subject_type: Mapped[str] = mapped_column(String(40))
    subject_id: Mapped[uuid.UUID] = mapped_column()
    currency: Mapped[str] = mapped_column(String(3))
    first_amount: Mapped[Decimal] = mapped_column()
    last_amount: Mapped[Decimal] = mapped_column()
    first_seen_on: Mapped[date] = mapped_column(Date)
    last_seen_on: Mapped[date] = mapped_column(Date)
    resolved_on: Mapped[date | None] = mapped_column(Date, default=None)
    resolution: Mapped[str | None] = mapped_column(String(16), default=None)
    recovered_amount: Mapped[Decimal | None] = mapped_column(default=None)
    # --- #671 AI layer: the latest ranking of the open items (null: not ranked, AI off or refused).
    # `ai_runs` is partitioned, so `ai_run_id` has no foreign key.
    ai_rank: Mapped[int | None] = mapped_column(default=None)
    ai_explanation: Mapped[str | None] = mapped_column(String(240), default=None)
    ai_run_id: Mapped[uuid.UUID | None] = mapped_column(default=None)
    ai_ranked_at: Mapped[datetime | None] = mapped_column(default=None)
