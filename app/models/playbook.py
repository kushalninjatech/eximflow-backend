"""Playbooks: reusable task templates with dates relative to a shipment's anchors (ADR 0390)."""

from __future__ import annotations

from typing import Any

from sqlalchemy import CheckConstraint, Index, String, Text, text
from sqlalchemy.dialects.postgresql import JSONB
from sqlalchemy.orm import Mapped, mapped_column

from app.db.base import (
    ArchiveMixin,
    AuditMixin,
    Base,
    TenantMixin,
    TimestampMixin,
    UUIDPrimaryKeyMixin,
    VersionMixin,
)


class Playbook(
    UUIDPrimaryKeyMixin, TenantMixin, TimestampMixin, AuditMixin, ArchiveMixin, VersionMixin, Base
):
    """A named list of steps. The steps are edited and versioned with the playbook as one unit, so
    they live in a JSONB array (`PlaybookStep` in `app/schemas/playbooks.py`), never queried alone."""

    __tablename__ = "playbooks"
    __table_args__ = (
        CheckConstraint("length(trim(name)) > 0", name="name_not_blank"),
        Index(
            "ux_playbooks_tenant_name_live",
            "tenant_id",
            text("lower(name)"),
            unique=True,
            postgresql_where=text("archived_at IS NULL"),
        ),
    )

    name: Mapped[str] = mapped_column(String(120))
    description: Mapped[str | None] = mapped_column(Text, default=None)
    applies_to: Mapped[str | None] = mapped_column(String(200), default=None)
    steps: Mapped[list[dict[str, Any]]] = mapped_column(
        JSONB, default=list, server_default=text("'[]'::jsonb")
    )
