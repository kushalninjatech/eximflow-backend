"""A workspace's AI-wide settings (ADR 0210 §5.2-5.3, ADR 0213). One row per tenant.

Created by migration 0122 for the tickets that use it: the tenant-wide cap on automatic outward
actions and the anomaly hold, the "told you" digest schedule, and the monthly budget of a desk
case. `GET/PUT /ai/settings` reads and writes it; until a workspace saves its own row, the column
defaults are its settings.
"""

from __future__ import annotations

import uuid
from decimal import Decimal

from sqlalchemy import ARRAY, CheckConstraint, Index, Numeric, String, Uuid, text
from sqlalchemy.orm import Mapped, mapped_column

from app.core.autonomy_gates import (
    DEFAULT_WORKSPACE_DAILY_CAP,
    MAX_WORKSPACE_DAILY_CAP,
    MIN_WORKSPACE_DAILY_CAP,
)
from app.core.desk_constants import DEFAULT_CASE_BUDGET_USD
from app.db.base import Base, TenantMixin, TimestampMixin, UUIDPrimaryKeyMixin, VersionMixin

DIGEST_SCHEDULES = ("off", "daily", "twice_daily", "weekly")
DEFAULT_DIGEST = "daily"
# ADR 0210 §8.2: USD 0.50 a desk case a month (owner decision 2026-12-08, migration 0593).
DEFAULT_DESK_CASE_BUDGET_USD = DEFAULT_CASE_BUDGET_USD


class AIWorkspaceSettings(UUIDPrimaryKeyMixin, TenantMixin, TimestampMixin, VersionMixin, Base):
    __tablename__ = "ai_workspace_settings"
    __table_args__ = (
        Index("uq_ai_workspace_settings_tenant", "tenant_id", unique=True),
        CheckConstraint(
            f"daily_auto_cap >= {MIN_WORKSPACE_DAILY_CAP}"
            f" AND daily_auto_cap <= {MAX_WORKSPACE_DAILY_CAP}",
            name="daily_auto_cap_range",
        ),
        CheckConstraint(
            "digest IN (" + ", ".join(f"'{d}'" for d in DIGEST_SCHEDULES) + ")",
            name="digest_valid",
        ),
        CheckConstraint("desk_case_budget_usd >= 0", name="desk_case_budget_non_negative"),
    )

    # Automatic outward actions per day across the workspace.
    daily_auto_cap: Mapped[int] = mapped_column(
        default=DEFAULT_WORKSPACE_DAILY_CAP, server_default=text(str(DEFAULT_WORKSPACE_DAILY_CAP))
    )
    # Hold further automatic items for a person on a day far above the usual.
    anomaly_hold: Mapped[bool] = mapped_column(default=True, server_default=text("true"))
    digest: Mapped[str] = mapped_column(
        String(16), default=DEFAULT_DIGEST, server_default=text(f"'{DEFAULT_DIGEST}'")
    )
    # USD per desk case per month.
    desk_case_budget_usd: Mapped[Decimal] = mapped_column(
        Numeric(18, 4),
        default=DEFAULT_DESK_CASE_BUDGET_USD,
        server_default=text(str(DEFAULT_DESK_CASE_BUDGET_USD)),
    )
    updated_by: Mapped[uuid.UUID | None] = mapped_column(default=None)
    # #655: fixed roles that may use Purser. NULL = every member (the default).
    purser_roles: Mapped[list[str] | None] = mapped_column(ARRAY(String(32)), default=None)
    # Custom roles switched on; used only while `purser_roles` is not NULL.
    purser_custom_role_ids: Mapped[list[uuid.UUID]] = mapped_column(
        ARRAY(Uuid()), default=list, server_default=text("'{}'")
    )
