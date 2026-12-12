"""The owner dashboard (HOM-04, ADR 0123) — thin. Readable with `finance:read` or `trade:read`;
money amounts other than the order book need `finance:read`."""

from __future__ import annotations

from typing import Final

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
    # The plan's `/dashboards/{id}` row (RPT-01, RPT-15, #253) also matches this path.
    openapi_extra=screens("HOM-04", "RPT-01", "RPT-15"),
)
async def owner_dashboard(
    period: DashboardPeriod = DashboardPeriod.MONTH,
    service: OwnerDashboardService = Depends(get_owner_dashboard_service),
) -> OwnerDashboard:
    """Order book, cash, overdue receivables, proceeds deadlines, shipments at risk, approvals
    waiting and alerts: per currency and in the base currency at the listed rates."""
    return await service.dashboard(period)


# --- #670 owner dashboard: profit of the shipments invoiced in the period (before `/{dashboard_id}`)
from app.api.deps import get_owner_profit_service  # noqa: E402
from app.schemas.dashboard import OwnerProfit  # noqa: E402
from app.services.owner_profit_service import OwnerProfitService  # noqa: E402


@router.get(
    "/owner/profit",
    response_model=OwnerProfit,
    dependencies=[Depends(require_any(Permission.FINANCE_READ, Permission.TRADE_READ))],
    summary="Profit of the shipments invoiced in the period",
    openapi_extra=screens("HOM-04"),
)
async def owner_profit(
    period: DashboardPeriod = DashboardPeriod.MONTH,
    service: OwnerProfitService = Depends(get_owner_profit_service),
) -> OwnerProfit:
    """Total actual margin in the base currency, margin %, shipments still provisional and the
    five best and worst, from the per-shipment margins (members without margin visibility get no
    amounts)."""
    return await service.profit(period)


# --- end #670


# --- #253 dashboards: saved sets of report widgets (declared after `/owner`, so it keeps
# resolving to the owner dashboard; `dashboard_id` is a UUID, so "owner" never matches it).
import uuid  # noqa: E402
from typing import Annotated  # noqa: E402

from fastapi import Header, Query, Request, Response, status  # noqa: E402

from app.api.deps import get_dashboard_service, get_idempotency_service, require  # noqa: E402
from app.core.http import etag_for, parse_if_match  # noqa: E402
from app.core.shipment_constants import SavedViewScope  # noqa: E402
from app.schemas.dashboards import DashboardCreate, DashboardRead, DashboardUpdate  # noqa: E402
from app.schemas.pagination import Page  # noqa: E402
from app.services.dashboard_service import DashboardService  # noqa: E402
from app.services.idempotency_service import IdempotencyService  # noqa: E402

DASHBOARD_READ = [Depends(require(Permission.TRADE_READ))]
DASHBOARD_SCREENS = screens("RPT-01", "RPT-15")
DashboardSvc = Annotated[DashboardService, Depends(get_dashboard_service)]
# Tagged "reports" (the ticket's contract), so a router of its own; its routes join `router` last.
reports_router = APIRouter(prefix="/dashboards", tags=["reports"])


@reports_router.get(
    "",
    response_model=Page[DashboardRead],
    dependencies=DASHBOARD_READ,
    summary="Dashboards: mine and the team's, by name",
    openapi_extra=DASHBOARD_SCREENS,
)
async def list_dashboards(
    service: DashboardSvc,
    scope: SavedViewScope | None = None,
    include_archived: Annotated[
        bool, Query(description="Also list archived dashboards (workspace admins).")
    ] = False,
    cursor: str | None = None,
    limit: Annotated[int | None, Query(ge=1, le=200)] = None,
) -> Page[DashboardRead]:
    """Personal dashboards of the caller and every team dashboard; never another member's."""
    return await service.list(
        scope=scope, include_archived=include_archived, cursor=cursor, limit=limit
    )


@reports_router.post(
    "",
    response_model=DashboardRead,
    status_code=status.HTTP_201_CREATED,
    dependencies=DASHBOARD_READ,
    summary="Create a dashboard",
    openapi_extra=DASHBOARD_SCREENS,
)
async def create_dashboard(
    body: DashboardCreate,
    request: Request,
    response: Response,
    service: DashboardSvc,
    idempotency_key: Annotated[str | None, Header()] = None,
    idempotency: IdempotencyService = Depends(get_idempotency_service),
) -> DashboardRead:
    """Team dashboards and the workspace default need `settings:manage`."""
    created = await idempotency.run(
        idempotency_key,
        method="POST",
        path=request.url.path,
        body=body,
        status=status.HTTP_201_CREATED,
        call=lambda: service.create(body),
        model=DashboardRead,
        reload=service.get,
    )
    response.headers["ETag"] = etag_for(created.version)
    return created


@reports_router.get(
    "/{dashboard_id}",
    response_model=DashboardRead,
    dependencies=DASHBOARD_READ,
    summary="A dashboard with its widgets",
    openapi_extra=DASHBOARD_SCREENS,
)
async def get_dashboard(
    dashboard_id: uuid.UUID, response: Response, service: DashboardSvc
) -> DashboardRead:
    """Widgets the caller's role can't see come back with `unavailable: true`."""
    dashboard = await service.get(dashboard_id)
    response.headers["ETag"] = etag_for(dashboard.version)
    return dashboard


@reports_router.patch(
    "/{dashboard_id}",
    response_model=DashboardRead,
    dependencies=DASHBOARD_READ,
    summary="Rename a dashboard, replace its widgets or set the default",
    openapi_extra=DASHBOARD_SCREENS,
)
async def update_dashboard(
    dashboard_id: uuid.UUID,
    body: DashboardUpdate,
    response: Response,
    service: DashboardSvc,
    if_match: Annotated[str | None, Header()] = None,
) -> DashboardRead:
    dashboard = await service.update(dashboard_id, body, expected_version=parse_if_match(if_match))
    response.headers["ETag"] = etag_for(dashboard.version)
    return dashboard


@reports_router.delete(
    "/{dashboard_id}",
    status_code=status.HTTP_204_NO_CONTENT,
    dependencies=DASHBOARD_READ,
    summary="Archive a dashboard",
    openapi_extra=DASHBOARD_SCREENS,
)
async def archive_dashboard(
    dashboard_id: uuid.UUID,
    service: DashboardSvc,
    if_match: Annotated[str | None, Header()] = None,
) -> None:
    await service.archive(dashboard_id, expected_version=parse_if_match(if_match))


@reports_router.post(
    "/{dashboard_id}/restore",
    response_model=DashboardRead,
    dependencies=DASHBOARD_READ,
    summary="Restore an archived dashboard",
    openapi_extra=DASHBOARD_SCREENS,
)
async def restore_dashboard(
    dashboard_id: uuid.UUID,
    response: Response,
    service: DashboardSvc,
    if_match: Annotated[str | None, Header()] = None,
) -> DashboardRead:
    dashboard = await service.restore(dashboard_id, expected_version=parse_if_match(if_match))
    response.headers["ETag"] = etag_for(dashboard.version)
    return dashboard


router.routes.extend(reports_router.routes)


# Where app/api/v1/router.py includes this module's routers (#799).
ROUTER_ORDER: Final[int] = 900
