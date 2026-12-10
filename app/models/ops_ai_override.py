"""Per-workspace platform AI override (#716, ADR 0706, migration 0708).

`ops_workspace_ai_overrides` is a **global** table (no `tenant_id`, no RLS): at most one row per
workspace, keyed by `workspace_id`. No row = no override. A row turns all AI (`all_off`) or the
listed features (`features_off`) off for that workspace, above its own AI settings (reason
`platform_override`). Tenant sessions read only their own row (by `app.tenant_id`); only `/ops/v1`
writes it, and clearing deletes the row.
"""

from __future__ import annotations

import uuid
from datetime import datetime

from sqlalchemy import CheckConstraint, ForeignKey, String, func, text
from sqlalchemy.dialects.postgresql import ARRAY
from sqlalchemy.orm import Mapped, mapped_column

from app.db.base import Base


class OpsWorkspaceAIOverride(Base):
    __tablename__ = "ops_workspace_ai_overrides"
    __table_args__ = (
        CheckConstraint("all_off OR cardinality(features_off) > 0", name="something_off"),
    )

    workspace_id: Mapped[uuid.UUID] = mapped_column(
        ForeignKey("tenants.id", ondelete="CASCADE"), primary_key=True
    )
    all_off: Mapped[bool] = mapped_column(default=False, server_default=text("false"))
    features_off: Mapped[list[str]] = mapped_column(
        ARRAY(String(40)), server_default=text("'{}'"), default=list
    )
    reason: Mapped[str] = mapped_column(String(500))
    set_by: Mapped[uuid.UUID | None] = mapped_column(
        ForeignKey("users.id", ondelete="SET NULL"), default=None
    )
    set_at: Mapped[datetime] = mapped_column(server_default=func.now())
