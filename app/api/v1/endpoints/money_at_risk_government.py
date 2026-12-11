"""Owed by the government (HOM-04, #866) — thin. A read-only view over money at risk, so it needs
`finance:read` like it (every line is money)."""

from __future__ import annotations

from typing import Annotated

from fastapi import APIRouter, Depends, Query

from app.api.deps import require
from app.api.deps.government_owed import get_government_owed_service
from app.api.deps.money_at_risk import get_money_at_risk_service
from app.api.screens import screens
from app.core.permissions import Permission
from app.schemas.government_owed import GovernmentOwed
from app.services.money_at_risk import MoneyAtRiskService
from app.services.money_at_risk.government import GovernmentOwedService

router = APIRouter(prefix="/money-at-risk", tags=["money at risk"])

# `/money-at-risk/government` is a fixed path; no other route under the prefix takes a path
# parameter, so the default order is enough.

SCREENS = screens("HOM-04")
Groups = Annotated[
    list[str] | None, Query(description="Only these groups (programme codes, or SCRIPS)")
]


@router.get(
    "/government",
    response_model=GovernmentOwed,
    dependencies=[Depends(require(Permission.FINANCE_READ))],
    summary="What the government owes: refunds, drawback, incentives and unused scrips",
    openapi_extra=SCREENS,
)
async def owed_by_government(
    group: Groups = None,
    service: GovernmentOwedService = Depends(get_government_owed_service),
    risk: MoneyAtRiskService = Depends(get_money_at_risk_service),
) -> GovernmentOwed:
    """One total and a group per programme, each item with the days it has waited, its status
    and the next step, oldest first. The same lines and figures as money at risk, over every
    line (not the list's 200)."""
    return await service.owed(risk, tuple(group or ()))
