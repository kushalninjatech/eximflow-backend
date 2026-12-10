"""My notifications (SH-05) and notification preferences (SH-07). New notifications also arrive
live on `GET /stream` as `notification.created` events, visible only to their recipient."""

from __future__ import annotations

import uuid
from typing import Annotated, Final

from fastapi import APIRouter, Depends, Header, Query, Response

from app.api.deps import get_notification_service
from app.api.screens import screens
from app.core.http import etag_for, parse_if_match
from app.schemas.notification import (
    NotificationPage,
    NotificationPreferencesRead,
    NotificationPreferencesWrite,
    NotificationRead,
    ReadAllResult,
)
from app.services.notification_service import NotificationService

router = APIRouter(tags=["notifications"])

Service = Annotated[NotificationService, Depends(get_notification_service)]


@router.get(
    "/notifications",
    response_model=NotificationPage,
    summary="My notifications, newest first",
    openapi_extra=screens("SH-05"),
)
async def list_notifications(
    service: Service,
    unread: bool | None = None,
    cursor: str | None = None,
    limit: Annotated[int | None, Query(ge=1, le=200)] = None,
) -> NotificationPage:
    return await service.list(unread=unread, cursor=cursor, limit=limit)


@router.post(
    "/notifications/read-all", response_model=ReadAllResult, openapi_extra=screens("SH-05")
)
async def mark_all_notifications_read(service: Service) -> ReadAllResult:
    return await service.mark_all_read()


@router.post(
    "/notifications/{notification_id}/read",
    response_model=NotificationRead,
    openapi_extra=screens("SH-05"),
)
async def mark_notification_read(notification_id: uuid.UUID, service: Service) -> NotificationRead:
    return await service.mark_read(notification_id)


@router.get(
    "/me/notification-preferences",
    response_model=NotificationPreferencesRead,
    openapi_extra=screens("SH-07"),
)
async def get_notification_preferences(
    response: Response, service: Service
) -> NotificationPreferencesRead:
    prefs = await service.preferences()
    response.headers["ETag"] = etag_for(prefs.version)
    return prefs


@router.put(
    "/me/notification-preferences",
    response_model=NotificationPreferencesRead,
    summary="Channels per notification type and the daily digest",
    openapi_extra=screens("SH-07"),
)
async def put_notification_preferences(
    body: NotificationPreferencesWrite,
    response: Response,
    service: Service,
    if_match: Annotated[str | None, Header()] = None,
) -> NotificationPreferencesRead:
    expected = parse_if_match(if_match) if if_match is not None else None
    prefs = await service.put_preferences(body, expected_version=expected)
    response.headers["ETag"] = etag_for(prefs.version)
    return prefs


# Where app/api/v1/router.py includes this module's routers (#799).
ROUTER_ORDER: Final[int] = 730
