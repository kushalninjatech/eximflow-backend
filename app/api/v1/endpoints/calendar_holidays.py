"""Workspace holiday overrides (#35, CAL-01, SET-01) and business-day arithmetic."""

from __future__ import annotations

import uuid
from datetime import date
from typing import Annotated, Final

from fastapi import APIRouter, Depends, Header, Query, Request, status

from app.api.deps import get_holiday_override_service, get_idempotency_service, require
from app.api.screens import screens
from app.core.permissions import Permission
from app.schemas.calendar import (
    BusinessDay,
    HolidayList,
    HolidayOverrideCreate,
    HolidayOverrideRead,
)
from app.services.holiday_override_service import MAX_BUSINESS_DAYS, HolidayOverrideService
from app.services.idempotency_service import IdempotencyService

router = APIRouter(prefix="/calendar", tags=["calendar"])

READ = [Depends(require(Permission.TRADE_READ))]
WRITE = [Depends(require(Permission.SETTINGS_MANAGE))]
SCREENS = screens("CAL-01", "SET-01")
Service = Annotated[HolidayOverrideService, Depends(get_holiday_override_service)]
Country = Annotated[str, Query(min_length=2, max_length=2, description="ISO 3166-1 alpha-2.")]


@router.get(
    "/holidays",
    response_model=HolidayList,
    operation_id="list_calendar_holidays",
    summary="Holidays of a country and year",
    description=(
        "The public holidays of the country's calendar for the year plus the workspace's own "
        "changes, each with its `source`. A library holiday the workspace made a working day is "
        "listed with `kind` remove."
    ),
    dependencies=READ,
    openapi_extra=SCREENS,
)
async def list_holidays(
    service: Service, country: Country, year: Annotated[int, Query(ge=1900, le=2200)]
) -> HolidayList:
    return await service.holidays(country, year)


@router.post(
    "/holidays",
    response_model=HolidayOverrideRead,
    status_code=status.HTTP_201_CREATED,
    operation_id="add_calendar_holiday_override",
    summary="Add or remove a holiday for this workspace",
    description=(
        "`add` makes a day a non-business day (a moon-sighted holiday, a port closure); `remove` "
        "makes a library holiday a business day. Every deadline of the workspace uses it. "
        "Duplicate live change for the same country, subdivision and day: 409 "
        "`holiday_override_exists`."
    ),
    dependencies=WRITE,
    openapi_extra=SCREENS,
)
async def add_holiday_override(
    body: HolidayOverrideCreate,
    request: Request,
    service: Service,
    idempotency_key: Annotated[str | None, Header()] = None,
    idempotency: IdempotencyService = Depends(get_idempotency_service),
) -> HolidayOverrideRead:
    return await idempotency.run(
        idempotency_key,
        method="POST",
        path=request.url.path,
        body=body,
        status=status.HTTP_201_CREATED,
        call=lambda: service.create(body),
        model=HolidayOverrideRead,
    )


@router.delete(
    "/holidays/{override_id}",
    status_code=status.HTTP_204_NO_CONTENT,
    operation_id="archive_calendar_holiday_override",
    summary="Undo a holiday change",
    description="Archives the change (the row is kept) and the day reverts to the library.",
    dependencies=WRITE,
    openapi_extra=SCREENS,
)
async def archive_holiday_override(override_id: uuid.UUID, service: Service) -> None:
    await service.archive(override_id)


@router.get(
    "/business-days",
    response_model=BusinessDay,
    operation_id="calendar_business_days",
    summary="The day N business days after a date",
    description=(
        "Uses the same calendar as every server-side deadline: weekend and public holidays of "
        "the country plus this workspace's holiday changes. `days` 0 rolls forward to a "
        "business day."
    ),
    dependencies=READ,
    openapi_extra=SCREENS,
)
async def business_days(
    service: Service,
    country: Country,
    start: Annotated[date, Query(alias="from")],
    days: Annotated[int, Query(ge=0, le=MAX_BUSINESS_DAYS)],
) -> BusinessDay:
    return await service.business_days(country, start, days)


# Where app/api/v1/router.py includes this module's routers (#799).
ROUTER_ORDER: Final[int] = 1710
