"""AI usage and allowances (ADR 0214, screen AI-14): this month's usage per meter against the
plan's allowance, the usage rows as CSV, and what happens at 100% (`pause` or `continue`).
Owners and admins. Meters only: no prices and no internal cost. Thin."""

from __future__ import annotations

from typing import Annotated, Final

from fastapi import APIRouter, Depends, Path, Query, Response

from app.api.deps import get_ai_usage_service, require
from app.api.screens import screens
from app.core.permissions import Permission
from app.schemas.ai_usage import AIUsageAllowanceUpdate, AIUsageRead
from app.services.ai_usage_service import AIUsageService

router = APIRouter(
    prefix="/ai/usage",
    tags=["ai usage"],
    dependencies=[Depends(require(Permission.SETTINGS_MANAGE))],
)

Service = Annotated[AIUsageService, Depends(get_ai_usage_service)]
Period = Annotated[
    str | None,
    Query(
        pattern=r"^\d{4}-\d{2}$",
        description="A month in the workspace's time zone, like 2027-01 (default: this month).",
    ),
]
MeterKey = Annotated[str, Path(pattern=r"^[a-z_]{1,40}$", description="A meter key.")]


@router.get(
    "",
    response_model=AIUsageRead,
    summary="AI usage this month against the allowances",
    openapi_extra=screens("AI-14"),
)
async def get_ai_usage(service: Service, period: Period = None) -> AIUsageRead:
    """Every meter's usage for the month, its allowance, overage and whether its AI is paused.
    With AI off (or no usage) every meter reads zero."""
    return await service.overview(period)


@router.get(
    "/export",
    response_class=Response,
    summary="AI usage rows as CSV",
    responses={200: {"content": {"text/csv": {}}}},
    openapi_extra=screens("AI-14"),
)
async def export_ai_usage(
    service: Service,
    period: Period = None,
    meter: Annotated[str | None, Query(pattern=r"^[a-z_]{1,40}$")] = None,
) -> Response:
    """One row per metered event of the month (time, meter, quantity, overage, feature and the
    record it was about, by id). No message or document content."""
    export = await service.export(period, meter)
    return Response(
        content=export.data,
        media_type=export.media_type,
        headers={
            "Content-Disposition": f'attachment; filename="{export.filename}"',
            "X-Content-Type-Options": "nosniff",
            "Cache-Control": "no-store",
        },
    )


@router.put(
    "/allowances/{meter}",
    response_model=AIUsageRead,
    summary="Choose what happens at 100% of a meter's allowance",
    openapi_extra=screens("AI-14"),
)
async def set_ai_usage_behaviour(
    meter: MeterKey, body: AIUsageAllowanceUpdate, service: Service
) -> AIUsageRead:
    """`pause`: the meter's AI features stop until next month and people carry on by hand.
    `continue`: AI carries on and the extra is recorded as overage. Audited."""
    return await service.set_behaviour(meter, body.behaviour)


# Where app/api/v1/router.py includes this module's routers (#799).
ROUTER_ORDER: Final[int] = 510
