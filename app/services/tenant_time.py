"""Tenant time-zone helpers. A leaf module (models and the clock only) so any service can import it."""

from __future__ import annotations

from datetime import date
from zoneinfo import ZoneInfo, ZoneInfoNotFoundError

from app.core import clock
from app.models.tenant import Tenant

__all__ = ["tenant_today", "tenant_zone"]


def tenant_zone(tenant: Tenant | None) -> ZoneInfo:
    try:
        return ZoneInfo(tenant.timezone if tenant is not None else "UTC")
    except (ZoneInfoNotFoundError, ValueError):
        return ZoneInfo("UTC")


def tenant_today(tenant: Tenant | None) -> date:
    return clock.now().astimezone(tenant_zone(tenant)).date()
