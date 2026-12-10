"""Workspace holiday overrides (#35): a day the workspace treats as a holiday the library cannot
know (a moon-sighted Eid, a port closure) or as a business day despite a library holiday."""

from __future__ import annotations

from datetime import date
from enum import StrEnum

from sqlalchemy import Date, Index, String, text
from sqlalchemy.orm import Mapped, mapped_column

from app.db.base import (
    ArchiveMixin,
    AuditMixin,
    Base,
    TenantMixin,
    TimestampMixin,
    UUIDPrimaryKeyMixin,
    enum_check,
)


class HolidayOverrideKind(StrEnum):
    ADD = "add"  # a non-business day the library does not list
    REMOVE = "remove"  # a business day although the library lists a holiday


class HolidayOverride(
    UUIDPrimaryKeyMixin, TenantMixin, TimestampMixin, AuditMixin, ArchiveMixin, Base
):
    __tablename__ = "holiday_overrides"
    __table_args__ = (
        enum_check("kind", HolidayOverrideKind),
        Index(
            "uq_holiday_overrides_live",
            "tenant_id",
            "country",
            text("(coalesce(subdivision, ''))"),
            "day",
            unique=True,
            postgresql_where=text("archived_at IS NULL"),
        ),
    )

    country: Mapped[str] = mapped_column(String(2))
    subdivision: Mapped[str | None] = mapped_column(String(6), default=None)
    day: Mapped[date] = mapped_column(Date)  # a local calendar date, never a timestamp
    kind: Mapped[str] = mapped_column(String(8))
    reason: Mapped[str] = mapped_column(String(300))
