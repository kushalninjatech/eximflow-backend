"""The owner dashboard (HOM-04, ADR 0123) — thin. Readable with `finance:read` or `trade:read`;
money amounts other than the order book need `finance:read`."""

from __future__ import annotations

from fastapi import APIRouter, Depends

from app.api.deps import get_owner_dashboard_service, require_any
from app.api.screens import screens
from app.core.money_constants import DashboardPeriod
from app.core.permissions import Permission
from app.schemas.dashboard import OwnerDashboard
from app.services.owner_dashboard_service import OwnerDashboardService

router = APIRouter(prefix="/dashboards", tags=["dashboards"])


@router.get(
    "/owner",
    response_model=OwnerDashboard,
    dependencies=[Depends(require_any(Permission.FINANCE_READ, Permission.TRADE_READ))],
    openapi_extra=screens("HOM-04"),
)
async def owner_dashboard(
    period: DashboardPeriod = DashboardPeriod.MONTH,
    service: OwnerDashboardService = Depends(get_owner_dashboard_service),
) -> OwnerDashboard:
    """Order book, cash, overdue receivables, proceeds deadlines, shipments at risk, approvals
    waiting and alerts: per currency and in the base currency at the listed rates."""
    return await service.dashboard(period)
