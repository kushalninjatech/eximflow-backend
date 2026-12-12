"""Per-workspace usage limit overrides (#717, ADR 0763, migration 0794).

`workspace_usage_limits`: a tenant table (FORCE RLS), at most one row per workspace and key (the
nine AI meters and `seats`). A row replaces the platform default (`platform_settings`, key
`usage_limits`) for that key; `limit_value` NULL = unlimited. No row = inherit the default.
"""

from __future__ import annotations

import uuid
from decimal import Decimal

from sqlalchemy import CheckConstraint, ForeignKey, String, UniqueConstraint
from sqlalchemy.orm import Mapped, mapped_column

from app.core.usage_limits import LIMIT_KEYS, LimitMode
from app.db.base import Base, TenantMixin, TimestampMixin, UUIDPrimaryKeyMixin


def _in(values: tuple[str, ...]) -> str:
    return ", ".join(f"'{v}'" for v in values)


class WorkspaceUsageLimit(UUIDPrimaryKeyMixin, TenantMixin, TimestampMixin, Base):
    __tablename__ = "workspace_usage_limits"
    __table_args__ = (
        UniqueConstraint("tenant_id", "key"),
        CheckConstraint(f"key IN ({_in(LIMIT_KEYS)})", name="key_valid"),
        CheckConstraint(f"mode IN ({_in(tuple(m.value for m in LimitMode))})", name="mode_valid"),
        CheckConstraint(
            "limit_value IS NULL OR (limit_value >= 0 AND limit_value <= 1000000)",
            name="limit_value_range",
        ),
    )

    tenant_id: Mapped[uuid.UUID] = mapped_column(
        ForeignKey("tenants.id", ondelete="CASCADE"), index=True
    )
    key: Mapped[str] = mapped_column(String(40))
    limit_value: Mapped[Decimal | None] = mapped_column(default=None)
    mode: Mapped[str] = mapped_column(String(20), default=LimitMode.ALERT_ONLY.value)
    note: Mapped[str | None] = mapped_column(String(500), default=None)
    updated_by: Mapped[uuid.UUID | None] = mapped_column(
        ForeignKey("users.id", ondelete="SET NULL"), default=None
    )
