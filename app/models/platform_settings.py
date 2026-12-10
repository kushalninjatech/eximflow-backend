"""Platform-wide settings an operator changes from `/ops` (#741, ADR 0760; shared with #713).

`platform_settings` is a **global** table (no `tenant_id`, no RLS; migration 0791): one row per
key, the value a JSON object. No row = the code default for that key. The app role may SELECT,
INSERT and UPDATE; every write is in `ops_audit`.
"""

from __future__ import annotations

import uuid
from datetime import datetime
from typing import Any

from sqlalchemy import CheckConstraint, ForeignKey, String, func
from sqlalchemy.dialects.postgresql import JSONB
from sqlalchemy.orm import Mapped, mapped_column

from app.db.base import Base


class PlatformSetting(Base):
    __tablename__ = "platform_settings"
    __table_args__ = (CheckConstraint("key ~ '^[a-z0-9_]+$'", name="key_format"),)

    key: Mapped[str] = mapped_column(String(80), primary_key=True)
    value: Mapped[dict[str, Any]] = mapped_column(JSONB)
    updated_at: Mapped[datetime] = mapped_column(server_default=func.now())
    updated_by: Mapped[uuid.UUID | None] = mapped_column(
        ForeignKey("users.id", ondelete="SET NULL"), default=None
    )
