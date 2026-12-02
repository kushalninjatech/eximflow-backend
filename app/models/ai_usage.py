"""AI usage meters and allowances (ADR 0214, migration 0123). Tenant tables (RLS).

- `ai_usage_events`: one row per metered event, range-partitioned by month on `occurred_at`
  (ADR 0006), so the primary key is `(id, occurred_at)` and the idempotency key is unique by
  code (an advisory lock per key, then a look-up across partitions) rather than by a constraint,
  which on a partitioned table would have to include the partition key. Events carry ids, counts
  and the AI runs behind them; never customer content.
- `ai_usage_monthly`: per period and meter, kept in step with every event in the same transaction
  (so allowance checks are one row read) and reconciled by the nightly rollup, which also adds
  the internal model cost (`cost_usd`, never shown to the workspace).
- `ai_usage_allowances`: per meter, what the plan includes and what happens at 100%.
"""

from __future__ import annotations

import uuid
from datetime import date, datetime
from decimal import Decimal

from sqlalchemy import CheckConstraint, Index, Numeric, String, Uuid
from sqlalchemy.dialects.postgresql import ARRAY
from sqlalchemy.orm import Mapped, mapped_column

from app.core.ai_usage import AllowanceBehaviour, Meter, MeterUnit
from app.core.ids import new_id
from app.db.base import (
    AuditMixin,
    Base,
    TenantMixin,
    TimestampMixin,
    UUIDPrimaryKeyMixin,
    enum_check,
)

COST = Numeric(18, 8)


class AIUsageEvent(TenantMixin, Base):
    __tablename__ = "ai_usage_events"
    __table_args__ = (
        enum_check("meter", Meter),
        enum_check("unit", MeterUnit),
        CheckConstraint("quantity > 0", name="quantity_positive"),
        CheckConstraint(
            "overage_quantity >= 0 AND overage_quantity <= quantity", name="overage_valid"
        ),
        CheckConstraint("EXTRACT(DAY FROM period) = 1", name="period_first_day"),
        Index("ix_ai_usage_events_idempotency_key", "tenant_id", "idempotency_key"),
        Index("ix_ai_usage_events_period_meter", "tenant_id", "period", "meter"),
        {"postgresql_partition_by": "RANGE (occurred_at)"},
    )

    id: Mapped[uuid.UUID] = mapped_column(primary_key=True, default=new_id)
    occurred_at: Mapped[datetime] = mapped_column(primary_key=True)
    # First day of the workspace's local month the event fell in (stamped once, never moved).
    period: Mapped[date]
    meter: Mapped[str] = mapped_column(String(40))
    unit: Mapped[str] = mapped_column(String(20))
    quantity: Mapped[Decimal]
    # The part of `quantity` beyond the allowance when it was recorded.
    overage_quantity: Mapped[Decimal] = mapped_column(default=Decimal(0))
    feature: Mapped[str | None] = mapped_column(String(40), default=None)
    subject_type: Mapped[str | None] = mapped_column(String(40), default=None)
    subject_id: Mapped[uuid.UUID | None] = mapped_column(default=None)
    ai_run_ids: Mapped[list[uuid.UUID]] = mapped_column(ARRAY(Uuid()), default=list)
    idempotency_key: Mapped[str] = mapped_column(String(200))
    actor_type: Mapped[str] = mapped_column(String(20))


class AIUsageMonthly(UUIDPrimaryKeyMixin, TenantMixin, TimestampMixin, Base):
    __tablename__ = "ai_usage_monthly"
    __table_args__ = (
        enum_check("meter", Meter),
        CheckConstraint(
            "quantity >= 0 AND overage_quantity >= 0 AND overage_quantity <= quantity"
            " AND events >= 0 AND cost_usd >= 0",
            name="amounts_valid",
        ),
        CheckConstraint("EXTRACT(DAY FROM period) = 1", name="period_first_day"),
        Index("uq_ai_usage_monthly_period_meter", "tenant_id", "period", "meter", unique=True),
    )

    period: Mapped[date]
    meter: Mapped[str] = mapped_column(String(40))
    quantity: Mapped[Decimal] = mapped_column(default=Decimal(0))
    overage_quantity: Mapped[Decimal] = mapped_column(default=Decimal(0))
    events: Mapped[int] = mapped_column(default=0)
    # Internal model cost of the period's metered events (ai_runs, ADR 0015), set by the rollup.
    cost_usd: Mapped[Decimal] = mapped_column(COST, default=Decimal(0))
    # When the 80% and 100% notices went out this period (once each).
    warned_at: Mapped[datetime | None] = mapped_column(default=None)
    exhausted_at: Mapped[datetime | None] = mapped_column(default=None)
    rolled_up_at: Mapped[datetime | None] = mapped_column(default=None)


class AIUsageAllowance(UUIDPrimaryKeyMixin, TenantMixin, TimestampMixin, AuditMixin, Base):
    __tablename__ = "ai_usage_allowances"
    __table_args__ = (
        enum_check("meter", Meter),
        enum_check("behaviour", AllowanceBehaviour),
        CheckConstraint(
            "included_quantity IS NULL OR included_quantity >= 0", name="included_not_negative"
        ),
        Index("uq_ai_usage_allowances_meter", "tenant_id", "meter", unique=True),
    )

    meter: Mapped[str] = mapped_column(String(40))
    # What the plan includes per period; NULL = no allowance (nothing is paused or overage).
    included_quantity: Mapped[Decimal | None] = mapped_column(default=None)
    behaviour: Mapped[str] = mapped_column(String(20), default=AllowanceBehaviour.PAUSE.value)
