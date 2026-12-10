"""Alerts feed (HOM-04, HOM-01, ADR 0700) — thin. Reading needs `trade:read`; the sources decide
what each member sees. Snooze and assign need `trade:read` and the source's write permission
(checked by the service); writes are last-writer-wins (no If-Match)."""

from __future__ import annotations

import uuid
from datetime import date
from typing import Annotated, Final, Literal

from fastapi import APIRouter, Depends, Path, Query

from app.api.deps import get_alert_feed_service, require
from app.api.screens import screens
from app.core.alert_constants import ALERT_KEY_PATTERN, AlertKind
from app.core.exceptions import UnprocessableError
from app.core.money_constants import AlertSeverity
from app.core.permissions import Permission
from app.schemas.alerts import (
    AlertAssignRequest,
    AlertCounts,
    AlertItem,
    AlertPage,
    AlertSnoozeRequest,
)
from app.services.alerts.feed import AlertFeedService, AlertFilters

router = APIRouter(prefix="/alerts", tags=["alerts"])

READ = [Depends(require(Permission.TRADE_READ))]
SCREENS = screens("HOM-04", "HOM-01")
KEY = Annotated[str, Path(pattern=ALERT_KEY_PATTERN, description="kind:subject_type:subject_id")]


def _assignee(value: str | None) -> Literal["me", "none"] | uuid.UUID | None:
    if value is None or value in ("me", "none"):
        return value  # type: ignore[return-value]
    try:
        return uuid.UUID(value)
    except ValueError:
        raise UnprocessableError(
            "The assignee filter must be me, none or a member's id.",
            details={"code": "assignee_filter_invalid", "field": "assignee"},
        ) from None


@router.get("", response_model=AlertPage, dependencies=READ, openapi_extra=SCREENS)
async def list_alerts(
    kind: Annotated[list[AlertKind] | None, Query()] = None,
    severity: Annotated[list[AlertSeverity] | None, Query()] = None,
    assignee: Annotated[str | None, Query(description="me, none or a member's id")] = None,
    due_before: date | None = None,
    include_snoozed: bool = False,
    cursor: str | None = None,
    limit: Annotated[int | None, Query(ge=1, le=200)] = None,
    service: AlertFeedService = Depends(get_alert_feed_service),
) -> AlertPage:
    """Everything that needs attention, per record: most severe first, then by due date."""
    return await service.list(
        AlertFilters(
            kinds=tuple(kind or ()),
            severities=tuple(severity or ()),
            assignee=_assignee(assignee),
            due_before=due_before,
            include_snoozed=include_snoozed,
        ),
        cursor=cursor,
        limit=limit,
    )


@router.get("/count", response_model=AlertCounts, dependencies=READ, openapi_extra=SCREENS)
async def count_alerts(
    service: AlertFeedService = Depends(get_alert_feed_service),
) -> AlertCounts:
    """How many alerts are open by severity, how many are assigned to the caller and how many
    are snoozed. No filters; snoozed alerts are left out of `total`."""
    return await service.count()


@router.post(
    "/{alert_key}/snooze", response_model=AlertItem, dependencies=READ, openapi_extra=SCREENS
)
async def snooze_alert(
    alert_key: KEY,
    data: AlertSnoozeRequest,
    service: AlertFeedService = Depends(get_alert_feed_service),
) -> AlertItem:
    """Hide the alert until a date (at least an hour, at most 90 days ahead)."""
    return await service.snooze(alert_key, data)


@router.delete(
    "/{alert_key}/snooze", response_model=AlertItem, dependencies=READ, openapi_extra=SCREENS
)
async def unsnooze_alert(
    alert_key: KEY,
    service: AlertFeedService = Depends(get_alert_feed_service),
) -> AlertItem:
    """Bring a snoozed alert back at once."""
    return await service.unsnooze(alert_key)


@router.put(
    "/{alert_key}/assignee", response_model=AlertItem, dependencies=READ, openapi_extra=SCREENS
)
async def assign_alert(
    alert_key: KEY,
    data: AlertAssignRequest,
    service: AlertFeedService = Depends(get_alert_feed_service),
) -> AlertItem:
    """Hand the alert to an active member (`null` clears it); they are told in the app."""
    return await service.assign(alert_key, data)


# Where app/api/v1/router.py includes this module's routers (#799).
ROUTER_ORDER: Final[int] = 1630
