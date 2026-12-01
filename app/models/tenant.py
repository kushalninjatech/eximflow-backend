"""Tenant — one customer company. Global table: it is how a request finds its tenant."""

from __future__ import annotations

from sqlalchemy import CheckConstraint, String
from sqlalchemy.dialects.postgresql import ARRAY
from sqlalchemy.orm import Mapped, mapped_column

from app.core.constants import TenantStatus, TradeRole
from app.db.base import Base, TimestampMixin, UUIDPrimaryKeyMixin, enum_array_check, enum_check


class Tenant(UUIDPrimaryKeyMixin, TimestampMixin, Base):
    __tablename__ = "tenants"
    __table_args__ = (
        enum_check("status", TenantStatus),
        enum_array_check("trade_roles", TradeRole),
        CheckConstraint(
            "fiscal_year_start_month BETWEEN 1 AND 12", name="fiscal_year_start_month_valid"
        ),
    )

    name: Mapped[str] = mapped_column(String(200))
    slug: Mapped[str] = mapped_column(String(80), unique=True)
    # The auth provider's organization id (Clerk `o.id`); how a token finds its tenant.
    external_org_id: Mapped[str | None] = mapped_column(String(255), unique=True, default=None)
    status: Mapped[str] = mapped_column(String(16), default=TenantStatus.ACTIVE)
    # Regional cell this tenant's data lives in (ADR 0003).
    home_cell: Mapped[str] = mapped_column(String(40))
    country: Mapped[str] = mapped_column(String(2))
    base_currency: Mapped[str] = mapped_column(String(3))
    timezone: Mapped[str] = mapped_column(String(64), default="UTC")
    locale: Mapped[str] = mapped_column(String(16), default="en")
    fiscal_year_start_month: Mapped[int] = mapped_column(default=1)
    trade_roles: Mapped[list[str]] = mapped_column(
        ARRAY(String(16)), default=lambda: [TradeRole.EXPORTER.value]
    )
