"""What a person recorded about an onboarding step (ADR 0119 §2): completed or skipped. Whether a
step's data exists is computed from the records themselves, never stored here."""

from __future__ import annotations

import uuid
from datetime import datetime

from sqlalchemy import String, UniqueConstraint
from sqlalchemy.orm import Mapped, mapped_column

from app.core.setup_constants import OnboardingMark, OnboardingStep
from app.db.base import Base, TenantMixin, TimestampMixin, UUIDPrimaryKeyMixin, enum_check


class OnboardingStepMark(UUIDPrimaryKeyMixin, TenantMixin, TimestampMixin, Base):
    __tablename__ = "onboarding_steps"
    __table_args__ = (
        enum_check("step", OnboardingStep),
        enum_check("mark", OnboardingMark),
        UniqueConstraint("tenant_id", "step", name="uq_onboarding_steps_tenant_step"),
    )

    step: Mapped[str] = mapped_column(String(32))
    mark: Mapped[str] = mapped_column(String(16))
    marked_by: Mapped[uuid.UUID | None] = mapped_column(default=None)
    marked_at: Mapped[datetime]
