"""Per-workspace AI credit policy overrides (#741, ADR 0760, migration 0791).

`ai_credit_policy_overrides`: a tenant table (FORCE RLS), at most one row per workspace. Every
policy column is nullable: NULL inherits the platform default (`platform_settings`, key
`ai_credit_policy`). Deleting the row puts the workspace back on the defaults.
"""

from __future__ import annotations

import uuid
from decimal import Decimal

from sqlalchemy import CheckConstraint, ForeignKey, Numeric, String, UniqueConstraint
from sqlalchemy.orm import Mapped, mapped_column

from app.db.base import Base, TenantMixin, TimestampMixin, UUIDPrimaryKeyMixin, VersionMixin

MULTIPLE = Numeric(8, 2)
RATIO = Numeric(5, 4)


class AICreditPolicyOverride(UUIDPrimaryKeyMixin, TenantMixin, TimestampMixin, VersionMixin, Base):
    __tablename__ = "ai_credit_policy_overrides"
    __table_args__ = (
        UniqueConstraint("tenant_id"),
        CheckConstraint(
            "monthly_grant IS NULL OR (monthly_grant >= 0 AND monthly_grant <= 1000000)",
            name="monthly_grant_range",
        ),
        CheckConstraint(
            "at_zero IS NULL OR at_zero IN ('continue_and_alert', 'pause')", name="at_zero_valid"
        ),
        CheckConstraint(
            "runaway_multiple IS NULL OR (runaway_multiple >= 1 AND runaway_multiple <= 1000)",
            name="runaway_multiple_range",
        ),
        CheckConstraint(
            "low_ratio IS NULL OR (low_ratio >= 0 AND low_ratio < 1)", name="low_ratio_range"
        ),
    )

    tenant_id: Mapped[uuid.UUID] = mapped_column(
        ForeignKey("tenants.id", ondelete="CASCADE"), index=True
    )
    monthly_grant: Mapped[Decimal | None] = mapped_column(default=None)
    rollover: Mapped[bool | None] = mapped_column(default=None)
    at_zero: Mapped[str | None] = mapped_column(String(30), default=None)
    runaway_multiple: Mapped[Decimal | None] = mapped_column(MULTIPLE, default=None)
    low_ratio: Mapped[Decimal | None] = mapped_column(RATIO, default=None)
    # The operator's reason, shown in the console.
    note: Mapped[str | None] = mapped_column(String(500), default=None)
    updated_by: Mapped[uuid.UUID | None] = mapped_column(
        ForeignKey("users.id", ondelete="SET NULL"), default=None
    )
