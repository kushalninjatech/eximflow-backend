"""The destination country packs a workspace enables (SET-11, ADR 0105). The home pack (the
workspace's own country) is always on and isn't stored here."""

from __future__ import annotations

from sqlalchemy import CheckConstraint, Index, String
from sqlalchemy.orm import Mapped, mapped_column

from app.db.base import AuditMixin, Base, TenantMixin, TimestampMixin, UUIDPrimaryKeyMixin


class WorkspaceCountryPack(UUIDPrimaryKeyMixin, TenantMixin, TimestampMixin, AuditMixin, Base):
    __tablename__ = "workspace_country_packs"
    __table_args__ = (
        Index("uq_workspace_country_packs_code", "tenant_id", "pack_code", unique=True),
        CheckConstraint("pack_code ~ '^[A-Z]{2}$'", name="pack_code_format"),
    )

    # ISO alpha-2 country or "EU"; resolves through the pack registry.
    pack_code: Mapped[str] = mapped_column(String(8))
