"""Supplier pre-alerts on import shipments (#86, BM-90, ADR 0283).

A pre-alert row has no version of its own, so PATCH takes no `If-Match`; the shipment's ETD/ETA
change goes through the coordinator with the shipment's own version.
"""

from __future__ import annotations

import uuid
from typing import Annotated

from fastapi import APIRouter, Depends, Header, Request, Response, status

from app.api.deps import get_idempotency_service, require
from app.api.deps.pre_alerts import get_pre_alert_service
from app.api.screens import screens
from app.core.permissions import Permission
from app.schemas.import_side import PreAlertRead
from app.schemas.pre_alerts import PreAlertCreated, PreAlertInput, PreAlertList, PreAlertUpdate
from app.services.idempotency_service import IdempotencyService
from app.services.import_side.pre_alerts import PreAlertService

router = APIRouter(prefix="/shipments", tags=["shipments"])

Service = Annotated[PreAlertService, Depends(get_pre_alert_service)]
SCREENS = screens("SHP-23")


@router.post(
    "/{shipment_id}/pre-alerts",
    operation_id="create_pre_alert",
    response_model=PreAlertCreated,
    status_code=status.HTTP_201_CREATED,
    dependencies=[Depends(require(Permission.TRADE_WRITE))],
    summary="Record a supplier pre-alert on an import shipment",
    description="Moves the shipment's ETD/ETA to the pre-alert's and adds one follow-up task for"
    " each document not yet received (none twice). Import shipments only. Takes an"
    " `Idempotency-Key`.",
    openapi_extra=SCREENS,
)
async def create_pre_alert(
    shipment_id: uuid.UUID,
    body: PreAlertInput,
    request: Request,
    service: Service,
    idempotency: Annotated[IdempotencyService, Depends(get_idempotency_service)],
    idempotency_key: Annotated[str | None, Header()] = None,
) -> PreAlertCreated:
    return await idempotency.run(
        idempotency_key,
        method="POST",
        path=request.url.path,
        body=body,
        status=status.HTTP_201_CREATED,
        call=lambda: service.create(shipment_id, body),
        model=PreAlertCreated,
    )


@router.get(
    "/{shipment_id}/pre-alerts",
    operation_id="list_pre_alerts",
    response_model=PreAlertList,
    dependencies=[Depends(require(Permission.TRADE_READ))],
    summary="List the supplier pre-alerts of a shipment",
    description="Archived pre-alerts left out, newest first. The first one is the current one.",
    openapi_extra=SCREENS,
)
async def list_pre_alerts(shipment_id: uuid.UUID, service: Service) -> PreAlertList:
    return await service.list_pre_alerts(shipment_id)


@router.patch(
    "/{shipment_id}/pre-alerts/{pre_alert_id}",
    operation_id="update_pre_alert",
    response_model=PreAlertRead,
    dependencies=[Depends(require(Permission.TRADE_WRITE))],
    summary="Change a supplier pre-alert",
    description="Only the fields sent change; `documents` replaces the list. No `If-Match`.",
    openapi_extra=SCREENS,
)
async def update_pre_alert(
    shipment_id: uuid.UUID, pre_alert_id: uuid.UUID, body: PreAlertUpdate, service: Service
) -> PreAlertRead:
    return await service.update(shipment_id, pre_alert_id, body)


@router.delete(
    "/{shipment_id}/pre-alerts/{pre_alert_id}",
    operation_id="archive_pre_alert",
    status_code=status.HTTP_204_NO_CONTENT,
    dependencies=[Depends(require(Permission.TRADE_WRITE))],
    summary="Archive a supplier pre-alert",
    description="The record is kept; it no longer shows in the list.",
    openapi_extra=SCREENS,
)
async def archive_pre_alert(
    shipment_id: uuid.UUID, pre_alert_id: uuid.UUID, service: Service
) -> Response:
    await service.archive(shipment_id, pre_alert_id)
    return Response(status_code=status.HTTP_204_NO_CONTENT)
