"""Billing: what EximFlow sells and who bought what (ADR 0435, migration 0570).

- `billing_plans`, `billing_plan_prices`, `billing_plan_entitlements`: global reference data. The
  app role can only read them; migrations, the seed and the ops script write them.
- `workspace_subscriptions`: one row per workspace (tenant, FORCE RLS), written only by system
  code (lifecycle, provider webhooks, ops scripts) inside the tenant's transaction; history lives
  in audit and events.

No business data here, so the tables can move to the global control plane (ADR 0003 §4).
"""

from __future__ import annotations

import uuid
from datetime import date, datetime
from decimal import Decimal

from sqlalchemy import (
    CHAR,
    CheckConstraint,
    Date,
    ForeignKey,
    Index,
    String,
    Text,
    UniqueConstraint,
    text,
)
from sqlalchemy.orm import Mapped, mapped_column

from app.core.billing_constants import (
    FEATURE_PREFIX,
    BillingEntitlementKey,
    BillingProviderKey,
    PlanInterval,
    SubscriptionStatus,
)
from app.core.ids import new_id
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

_CURRENCY = "currency ~ '^[A-Z]{3}$'"


class BillingPlan(TimestampMixin, ArchiveMixin, Base):
    __tablename__ = "billing_plans"
    __table_args__ = (
        CheckConstraint("code ~ '^[a-z0-9_]+$'", name="code_format"),
        enum_check("interval", PlanInterval),
        CheckConstraint("trial_days >= 0", name="trial_days_not_negative"),
    )

    # 'starter' | 'growth' | 'scale' | future codes (one interval per plan).
    code: Mapped[str] = mapped_column(String(40), primary_key=True)
    name: Mapped[str] = mapped_column(String(120))
    description: Mapped[str | None] = mapped_column(Text, default=None)
    interval: Mapped[str] = mapped_column(String(10))
    trial_days: Mapped[int] = mapped_column(default=14, server_default=text("14"))
    # False: assigned by ops only, never offered on the plan picker.
    is_public: Mapped[bool] = mapped_column(default=True, server_default=text("true"))
    sort_order: Mapped[int] = mapped_column(default=0, server_default=text("0"))


class BillingPlanPrice(Base):
    """A plan's price in one currency from `effective_from` until the next row's date."""

    __tablename__ = "billing_plan_prices"
    __table_args__ = (
        CheckConstraint(_CURRENCY, name="currency_format"),
        CheckConstraint("amount >= 0", name="amount_not_negative"),
        CheckConstraint("extra_seat_amount >= 0", name="extra_seat_amount_not_negative"),
        UniqueConstraint("plan_code", "currency", "effective_from"),
    )

    id: Mapped[uuid.UUID] = mapped_column(primary_key=True, default=new_id)
    plan_code: Mapped[str] = mapped_column(String(40), ForeignKey("billing_plans.code"))
    currency: Mapped[str] = mapped_column(CHAR(3))
    amount: Mapped[Decimal]
    extra_seat_amount: Mapped[Decimal] = mapped_column(default=Decimal(0), server_default=text("0"))
    effective_from: Mapped[date] = mapped_column(Date)


class BillingPlanEntitlement(Base):
    """What a plan includes: seats and meter quantities per month (`int_value`, NULL =
    unlimited / no allowance) or a feature flag (`bool_value`)."""

    __tablename__ = "billing_plan_entitlements"
    __table_args__ = (
        enum_check("key", BillingEntitlementKey),
        CheckConstraint("int_value IS NULL OR int_value >= 0", name="int_value_not_negative"),
        CheckConstraint(
            f"(key LIKE '{FEATURE_PREFIX}%' AND int_value IS NULL AND bool_value IS NOT NULL)"
            f" OR (key NOT LIKE '{FEATURE_PREFIX}%' AND bool_value IS NULL)",
            name="value_shape",
        ),
    )

    plan_code: Mapped[str] = mapped_column(
        String(40), ForeignKey("billing_plans.code"), primary_key=True
    )
    key: Mapped[str] = mapped_column(String(60), primary_key=True)
    int_value: Mapped[Decimal | None] = mapped_column(default=None)
    bool_value: Mapped[bool | None] = mapped_column(default=None)


class WorkspaceSubscription(
    UUIDPrimaryKeyMixin, TenantMixin, TimestampMixin, AuditMixin, VersionMixin, Base
):
    """The workspace's one subscription (ADR 0435 §4). System code writes it; members read it."""

    __tablename__ = "workspace_subscriptions"
    __table_args__ = (
        CheckConstraint(_CURRENCY, name="currency_format"),
        enum_check("status", SubscriptionStatus),
        enum_check("provider", BillingProviderKey),
        CheckConstraint("extra_seats >= 0", name="extra_seats_not_negative"),
        CheckConstraint(
            "current_period_start IS NULL OR current_period_end IS NULL"
            " OR current_period_end > current_period_start",
            name="period_order",
        ),
        UniqueConstraint("tenant_id"),
        Index(
            "uq_workspace_subscriptions_provider_subscription",
            "provider",
            "provider_subscription_id",
            unique=True,
            postgresql_where=text("provider_subscription_id IS NOT NULL"),
        ),
    )

    # One row per workspace: the unique constraint is the tenant index (TenantMixin's plain index
    # would only duplicate it).
    tenant_id: Mapped[uuid.UUID] = mapped_column()
    plan_code: Mapped[str] = mapped_column(String(40), ForeignKey("billing_plans.code"))
    currency: Mapped[str] = mapped_column(CHAR(3))
    status: Mapped[str] = mapped_column(String(16))
    trial_ends_at: Mapped[datetime | None] = mapped_column(default=None)
    current_period_start: Mapped[datetime | None] = mapped_column(default=None)
    current_period_end: Mapped[datetime | None] = mapped_column(default=None)
    cancel_at_period_end: Mapped[bool] = mapped_column(default=False, server_default=text("false"))
    cancelled_at: Mapped[datetime | None] = mapped_column(default=None)
    past_due_since: Mapped[datetime | None] = mapped_column(default=None)
    extra_seats: Mapped[int] = mapped_column(default=0, server_default=text("0"))
    billing_email: Mapped[str | None] = mapped_column(String(320), default=None)
    # Which of the workspace's tax ids goes on our invoices. A plain FK, as elsewhere in the repo:
    # FK checks bypass RLS, so the database would accept another workspace's registration id. The
    # lifecycle service must load the registration in the tenant's own session before setting it.
    tax_registration_id: Mapped[uuid.UUID | None] = mapped_column(
        ForeignKey("company_registrations.id", ondelete="SET NULL"), default=None
    )
    provider: Mapped[str] = mapped_column(
        String(20),
        default=BillingProviderKey.FAKE.value,
        server_default=text(f"'{BillingProviderKey.FAKE.value}'"),
    )
    # Opaque references at the provider; never vendor field names in our columns.
    provider_customer_id: Mapped[str | None] = mapped_column(String(255), default=None)
    provider_subscription_id: Mapped[str | None] = mapped_column(String(255), default=None)
