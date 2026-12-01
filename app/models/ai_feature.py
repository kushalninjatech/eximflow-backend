"""`ai_feature_settings`: a workspace's own AI switches (ADR 0080).

One row per (tenant, key) the workspace has set; a key without a row inherits the deployment's
switch. `feature = 'all'` is the workspace-wide AI switch. `mode` (ADR 0212) is `off`, `shadow` or
`on`; NULL on rows written before modes existed means `on` when `enabled` (always `off` when not).
"""

from __future__ import annotations

from sqlalchemy import CheckConstraint, Index, String
from sqlalchemy.orm import Mapped, mapped_column

from app.core.ai_features import SETTING_KEYS, AIMode
from app.db.base import AuditMixin, Base, TenantMixin, TimestampMixin, UUIDPrimaryKeyMixin

_KEYS = ", ".join(f"'{k}'" for k in SETTING_KEYS)
_MODES = ", ".join(f"'{m.value}'" for m in AIMode)


class AIFeatureSetting(UUIDPrimaryKeyMixin, TenantMixin, TimestampMixin, AuditMixin, Base):
    __tablename__ = "ai_feature_settings"
    __table_args__ = (
        CheckConstraint(f"feature IN ({_KEYS})", name="feature_valid"),
        CheckConstraint(f"mode IS NULL OR mode IN ({_MODES})", name="mode_valid"),
        # `enabled` and `mode` agree: a switch that is off is mode `off`.
        CheckConstraint("mode IS NULL OR enabled = (mode <> 'off')", name="mode_matches_enabled"),
        Index("uq_ai_feature_settings_feature", "tenant_id", "feature", unique=True),
    )

    feature: Mapped[str] = mapped_column(String(40))
    enabled: Mapped[bool] = mapped_column()
    mode: Mapped[str | None] = mapped_column(String(8), default=None)

    @property
    def effective_mode(self) -> AIMode:
        if not self.enabled:
            return AIMode.OFF
        return AIMode(self.mode) if self.mode else AIMode.ON
