"""`ai_feature_settings`: a workspace's own AI switches (ADR 0080).

One row per (tenant, key) the workspace has set; a key without a row inherits the deployment's
switch. `feature = 'all'` is the workspace-wide AI switch.
"""

from __future__ import annotations

from sqlalchemy import CheckConstraint, Index, String
from sqlalchemy.orm import Mapped, mapped_column

from app.core.ai_features import SETTING_KEYS
from app.db.base import AuditMixin, Base, TenantMixin, TimestampMixin, UUIDPrimaryKeyMixin

_KEYS = ", ".join(f"'{k}'" for k in SETTING_KEYS)


class AIFeatureSetting(UUIDPrimaryKeyMixin, TenantMixin, TimestampMixin, AuditMixin, Base):
    __tablename__ = "ai_feature_settings"
    __table_args__ = (
        CheckConstraint(f"feature IN ({_KEYS})", name="feature_valid"),
        Index("uq_ai_feature_settings_feature", "tenant_id", "feature", unique=True),
    )

    feature: Mapped[str] = mapped_column(String(40))
    enabled: Mapped[bool] = mapped_column()
