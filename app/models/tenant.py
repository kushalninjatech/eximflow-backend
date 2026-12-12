"""Tenant — one customer company. Global table: it is how a request finds its tenant."""

from __future__ import annotations

import uuid
from datetime import date, datetime
from typing import Any

from sqlalchemy import CheckConstraint, ForeignKey, Index, String, false, text
from sqlalchemy.dialects.postgresql import ARRAY, JSONB
from sqlalchemy.orm import Mapped, mapped_column

from app.core.constants import TenantStatus, TradeRole
from app.core.platform_ops_constants import PlatformHold
from app.core.setup_constants import ScreeningStatus
from app.db.base import Base, TimestampMixin, UUIDPrimaryKeyMixin, enum_array_check, enum_check


class Tenant(UUIDPrimaryKeyMixin, TimestampMixin, Base):
    __tablename__ = "tenants"
    __table_args__ = (
        enum_check("status", TenantStatus),
        enum_check("screening_status", ScreeningStatus),
        enum_array_check("trade_roles", TradeRole),
        CheckConstraint(
            "fiscal_year_start_month BETWEEN 1 AND 12", name="fiscal_year_start_month_valid"
        ),
        # One workspace per (person, Idempotency-Key) created from the app (ADR 0457).
        Index(
            "uq_tenants_creation_key",
            "created_by_user_id",
            "creation_key",
            unique=True,
            postgresql_where=text("creation_key IS NOT NULL"),
        ),
        # --- #168 platform operators: the platform system workspace (ADR 0269) never has an
        # organisation, and there is exactly one.
        CheckConstraint("NOT is_platform OR external_org_id IS NULL", name="platform_has_no_org"),
        Index(
            "uq_tenants_platform", "is_platform", unique=True, postgresql_where=text("is_platform")
        ),
        # --- end #168
        # --- #714 platform holds (ADR 0704): null = no hold.
        enum_check("platform_hold", PlatformHold, nullable=True),
        Index(
            "ix_tenants_platform_hold",
            "platform_hold",
            postgresql_where=text("platform_hold IS NOT NULL"),
        ),
        # --- end #714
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
    # Company profile (SET-02, ONB-01; ADR 0078). `name` is the workspace's display name.
    legal_name: Mapped[str | None] = mapped_column(String(300), default=None)
    trade_name: Mapped[str | None] = mapped_column(String(200), default=None)
    # {"line1", "line2", "city", "region", "postal_code", "country"}
    registered_address: Mapped[dict[str, Any] | None] = mapped_column(JSONB, default=None)
    # [{"id", "name", "designation", "membership_id", "is_default"}]; a signatory who is a member
    # signs with that member's uploaded signature.
    signatories: Mapped[list[dict[str, Any]]] = mapped_column(JSONB, default=list)
    # Object keys (under the tenant's storage root) of the validated brand images.
    logo_key: Mapped[str | None] = mapped_column(String(300), default=None)
    letterhead_key: Mapped[str | None] = mapped_column(String(300), default=None)
    # Every request needs a second factor verified in the session (ADR 0119 §3; owners/admins
    # set it; enforced from the auth provider's session claims in `AuthService.resolve`).
    require_two_factor: Mapped[bool] = mapped_column(default=False, server_default=false())
    # Sign-up screening (ADR 0120): `review` when the workspace's jurisdiction is on the dated
    # list; the workspace keeps working until a person decides.
    screening_status: Mapped[str] = mapped_column(
        String(16), default=ScreeningStatus.CLEAR, server_default=text("'clear'")
    )
    screening_jurisdiction: Mapped[str | None] = mapped_column(String(8), default=None)
    screened_at: Mapped[datetime | None] = mapped_column(default=None)
    screening_list_version: Mapped[date | None] = mapped_column(default=None)
    # Created from the app (`POST /workspaces`, ADR 0457): by whom, with which Idempotency-Key and
    # request hash. NULL for tenants made by the auth provider's webhook, the seed CLI or tests.
    created_by_user_id: Mapped[uuid.UUID | None] = mapped_column(
        ForeignKey("users.id"), default=None
    )
    creation_key: Mapped[str | None] = mapped_column(String(200), default=None)
    creation_request_hash: Mapped[str | None] = mapped_column(String(64), default=None)
    # --- #168 platform operators: the platform system workspace (ADR 0269); platform-level AI
    # runs (regulatory watch) run under it. No token ever reaches it.
    is_platform: Mapped[bool] = mapped_column(default=False, server_default=false())
    # --- end #168
    # --- #714 platform holds (ADR 0704): EximFlow has put the workspace on hold (sign-up under
    # review, paused, not approved). Separate from `status` (a claim without an organisation is
    # `suspended` there, ADR 0457). The reason is internal: members never see it.
    platform_hold: Mapped[str | None] = mapped_column(String(20), default=None)
    platform_hold_reason: Mapped[str | None] = mapped_column(String(500), default=None)
    platform_hold_at: Mapped[datetime | None] = mapped_column(default=None)
    # --- end #714

    @property
    def has_logo(self) -> bool:
        return self.logo_key is not None

    @property
    def has_letterhead(self) -> bool:
        return self.letterhead_key is not None
