"""Compliance calendar (CMP-01) — thin. Read-only; claim and proceeds deadlines need
`finance:read` and are left out without it."""

from __future__ import annotations

from datetime import date
from typing import Annotated, Final

from fastapi import APIRouter, Depends, Query

from app.api.deps import get_compliance_calendar_service, require
from app.api.screens import screens
from app.core.permissions import Permission
from app.schemas.compliance_calendar import ComplianceCalendar, ComplianceKind
from app.services.compliance_calendar_service import ComplianceCalendarService

router = APIRouter(prefix="/compliance", tags=["compliance"])

Service = Annotated[ComplianceCalendarService, Depends(get_compliance_calendar_service)]


@router.get(
    "/calendar",
    response_model=ComplianceCalendar,
    dependencies=[Depends(require(Permission.TRADE_READ))],
    summary="Regulatory deadlines, soonest first",
    description=(
        "Registrations to renew, product certificates and party KYC files expiring, incentive "
        "claim deadlines and export-proceeds deadlines, sorted by `due_on`. Without `from` and "
        "`to` the window is 30 days back to 180 days ahead; at most 400 days "
        "between `from` and `to` (`calendar_range_too_long`). Each source returns at most 500 "
        "items. `claim_deadline` and `realisation_deadline` items need "
        "`finance:read`. The kinds `licence_expiry`, `eo_due` and `scrip_expiry` are accepted "
        "but have no source yet (licences and scrips arrive with E09), so they return no items."
    ),
    openapi_extra=screens("CMP-01"),
)
async def list_compliance_calendar(
    service: Service,
    from_: Annotated[date | None, Query(alias="from", description="First day (inclusive)")] = None,
    to: Annotated[date | None, Query(description="Last day (inclusive)")] = None,
    kind: Annotated[list[ComplianceKind] | None, Query(description="Only these kinds")] = None,
) -> ComplianceCalendar:
    return await service.calendar(start=from_, end=to, kinds=kind)


# Where app/api/v1/router.py includes this module's routers (#799).
ROUTER_ORDER: Final[int] = 1210
