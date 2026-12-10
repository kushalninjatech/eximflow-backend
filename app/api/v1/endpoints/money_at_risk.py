"""Money at risk (HOM-04, #661, ADR 0701) — thin. Reading needs `finance:read` (every line is
money); refreshing the snapshot needs `finance:write`."""

from __future__ import annotations

from typing import Annotated

from fastapi import APIRouter, Depends, Query

from app.api.deps import require
from app.api.deps.money_at_risk import get_money_at_risk_service
from app.api.screens import screens
from app.core.money_at_risk_constants import MoneyAtRiskKind
from app.core.permissions import Permission
from app.schemas.money_at_risk import MoneyAtRisk
from app.services.money_at_risk import MoneyAtRiskService

router = APIRouter(prefix="/money-at-risk", tags=["money at risk"])

SCREENS = screens("HOM-04")
Kinds = Annotated[list[MoneyAtRiskKind] | None, Query(description="Only these kinds")]


@router.get(
    "",
    response_model=MoneyAtRisk,
    dependencies=[Depends(require(Permission.FINANCE_READ))],
    summary="Money about to be lost or left unclaimed",
    openapi_extra=SCREENS,
)
async def money_at_risk(
    kind: Kinds = None,
    service: MoneyAtRiskService = Depends(get_money_at_risk_service),
) -> MoneyAtRisk:
    """One line per record with the amount, due date, a plain sentence and the next step, largest
    first in the base currency; totals per kind and overall, and what was recovered this fiscal
    year."""
    return await service.list(tuple(kind or ()))


@router.post(
    "/refresh",
    response_model=MoneyAtRisk,
    dependencies=[Depends(require(Permission.FINANCE_WRITE))],
    summary="Refresh the money-at-risk snapshot now",
    openapi_extra=SCREENS,
)
async def refresh_money_at_risk(
    kind: Kinds = None,
    service: MoneyAtRiskService = Depends(get_money_at_risk_service),
) -> MoneyAtRisk:
    """Runs the nightly snapshot for this workspace now (what was recovered or lost since the
    last one), then returns the list."""
    return await service.refresh(tuple(kind or ()))
