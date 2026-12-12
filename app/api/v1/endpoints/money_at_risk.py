"""Money at risk (HOM-04, #661, ADR 0701) — thin. Reading needs `finance:read` (every line is
money); refreshing the snapshot and drafting a next step need `finance:write`. The AI order and
the drafts are #671."""

from __future__ import annotations

from typing import Annotated

from fastapi import APIRouter, Depends, Path, Query, status

from app.api.deps import require
from app.api.deps.money_at_risk import (
    get_money_at_risk_draft_service,
    get_money_at_risk_refresh_service,
    get_money_at_risk_service,
)
from app.api.screens import screens
from app.core.money_at_risk_constants import MoneyAtRiskKind
from app.core.permissions import Permission
from app.schemas.money_at_risk import (
    MoneyAtRisk,
    MoneyAtRiskDraftRequest,
    MoneyAtRiskDraftResult,
    MoneyAtRiskOrder,
)
from app.services.money_at_risk import MoneyAtRiskService

router = APIRouter(prefix="/money-at-risk", tags=["money at risk"])

SCREENS = screens("HOM-04")
Kinds = Annotated[list[MoneyAtRiskKind] | None, Query(description="Only these kinds")]
Order = Annotated[
    MoneyAtRiskOrder,
    Query(description="`ai`: the latest AI ranking first, then the rest in the default order"),
]
ItemKey = Annotated[str, Path(max_length=130, description="The item's `key`")]


@router.get(
    "",
    response_model=MoneyAtRisk,
    dependencies=[Depends(require(Permission.FINANCE_READ))],
    summary="Money about to be lost or left unclaimed",
    openapi_extra=SCREENS,
)
async def money_at_risk(
    kind: Kinds = None,
    order: Order = "default",
    service: MoneyAtRiskService = Depends(get_money_at_risk_service),
) -> MoneyAtRisk:
    """One line per record with the amount, due date, a plain sentence and the next step, largest
    first in the base currency; totals per kind and overall, and what was recovered this fiscal
    year. With AI on, the latest snapshot's rank and sentence per line (`order=ai` sorts by it)."""
    return await service.list(tuple(kind or ()), order)


@router.post(
    "/refresh",
    response_model=MoneyAtRisk,
    dependencies=[Depends(require(Permission.FINANCE_WRITE))],
    summary="Refresh the money-at-risk snapshot now",
    openapi_extra=SCREENS,
)
async def refresh_money_at_risk(
    kind: Kinds = None,
    service: MoneyAtRiskService = Depends(get_money_at_risk_refresh_service),
) -> MoneyAtRisk:
    """Runs the nightly snapshot for this workspace now (what was recovered or lost since the
    last one; with AI on, a new ranking), then returns the list."""
    return await service.refresh(tuple(kind or ()))


@router.post(
    "/{item_key}/draft",
    response_model=MoneyAtRiskDraftResult,
    status_code=status.HTTP_201_CREATED,
    dependencies=[Depends(require(Permission.FINANCE_WRITE))],
    summary="Draft the next step of an item; it waits in Approvals",
    openapi_extra=SCREENS,
)
async def draft_money_at_risk(
    body: MoneyAtRiskDraftRequest,
    item_key: ItemKey,
    service: MoneyAtRiskService = Depends(get_money_at_risk_draft_service),
) -> MoneyAtRiskDraftResult:
    """A message to the chosen party (a claim follow-up, a letter to the bank, a reminder):
    written by AI from the item's facts, or from the template with AI off. Nothing is sent until
    a person approves it in Approvals."""
    return await service.draft(item_key, body)
