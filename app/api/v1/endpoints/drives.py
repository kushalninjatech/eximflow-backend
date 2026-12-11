"""Cloud drives (ADR 0418) — thin: connect, list, set the root folder, disconnect, browse; save a
shipment's final documents to the drive; import a file from the drive as a document."""

from __future__ import annotations

import uuid
from typing import Annotated, Final

from fastapi import APIRouter, Depends, Header, Query, Response, status

from app.api.deps import (
    get_drive_import_service,
    get_drive_service,
    require,
    require_any,
)
from app.api.ratelimits import sensitive_action_limit
from app.api.screens import screens
from app.core.http import etag_for, parse_if_match
from app.core.permissions import Permission
from app.schemas.document import DocumentUploadResult
from app.schemas.drive import (
    DriveBrowseRead,
    DriveConnect,
    DriveConnectionRead,
    DriveConnectionUpdate,
    DriveConnectStart,
    DriveImport,
    DrivesRead,
    ShipmentDriveSyncRead,
    ShipmentDriveSyncsRead,
    ShipmentDriveSyncStart,
    ShipmentDriveSyncStarted,
    ShipmentDriveSyncUpdate,
)
from app.services.drive_service import DriveService

router = APIRouter(prefix="/integrations/drives", tags=["integrations"])
shipments_router = APIRouter(prefix="/shipments", tags=["shipments"])
documents_router = APIRouter(prefix="/documents", tags=["documents"])

READ = [Depends(require(Permission.TENANT_READ))]
MANAGE = [Depends(require(Permission.INTEGRATIONS_MANAGE))]
# Connecting and disconnecting accounts is auth-sensitive (ADR 0066).
MANAGE_LIMITED = [*MANAGE, Depends(sensitive_action_limit("integrations"))]
# Members picking a file for an upload browse the drive too.
BROWSE = [Depends(require_any(Permission.INTEGRATIONS_MANAGE, Permission.DOCUMENTS_WRITE))]
TRADE_READ = [Depends(require(Permission.TRADE_READ))]
DOCUMENTS_WRITE = [Depends(require(Permission.DOCUMENTS_WRITE))]

DriveItemQuery = Annotated[str | None, Query(min_length=1, max_length=255)]


@router.post(
    "",
    response_model=DriveConnectStart,
    status_code=status.HTTP_201_CREATED,
    dependencies=MANAGE_LIMITED,
    summary="Connect a cloud drive (returns the provider's sign-in link)",
    openapi_extra=screens("SET-13"),
)
async def connect_drive(
    body: DriveConnect, service: DriveService = Depends(get_drive_service)
) -> DriveConnectStart:
    return await service.connect(body.provider)


@router.get(
    "",
    response_model=DrivesRead,
    dependencies=READ,
    summary="Cloud drives this workspace can connect, and their connections",
    openapi_extra=screens("SET-13"),
)
async def list_drives(service: DriveService = Depends(get_drive_service)) -> DrivesRead:
    return await service.overview()


@router.patch(
    "/{connection_id}",
    response_model=DriveConnectionRead,
    dependencies=MANAGE,
    summary="Choose the drive folder shipments are saved under",
    openapi_extra=screens("SET-13"),
)
async def update_drive(
    connection_id: uuid.UUID,
    body: DriveConnectionUpdate,
    response: Response,
    if_match: Annotated[str | None, Header()] = None,
    service: DriveService = Depends(get_drive_service),
) -> DriveConnectionRead:
    read = await service.update(connection_id, body, expected_version=parse_if_match(if_match))
    response.headers["ETag"] = etag_for(read.version)
    return read


@router.delete(
    "/{connection_id}",
    status_code=status.HTTP_204_NO_CONTENT,
    dependencies=MANAGE_LIMITED,
    summary="Disconnect a cloud drive (access is revoked through the outbox)",
    openapi_extra=screens("SET-13"),
)
async def disconnect_drive(
    connection_id: uuid.UUID, service: DriveService = Depends(get_drive_service)
) -> None:
    await service.disconnect(connection_id)


@router.get(
    "/{connection_id}/browse",
    response_model=DriveBrowseRead,
    dependencies=BROWSE,
    summary="Folders and files in a drive folder (the top level without folder_id)",
    openapi_extra=screens("SET-13", "DOC-01"),
)
async def browse_drive(
    connection_id: uuid.UUID,
    folder_id: DriveItemQuery = None,
    page_token: Annotated[str | None, Query(min_length=1, max_length=2000)] = None,
    service: DriveService = Depends(get_drive_service),
) -> DriveBrowseRead:
    return await service.browse(connection_id, folder_id, page_token)


@shipments_router.post(
    "/{shipment_id}/drive-sync",
    response_model=ShipmentDriveSyncStarted,
    status_code=status.HTTP_202_ACCEPTED,
    dependencies=DOCUMENTS_WRITE,
    summary="Save the shipment's final documents to a drive (proposed in Approvals)",
    openapi_extra=screens("SHP-03"),
)
async def start_shipment_drive_sync(
    shipment_id: uuid.UUID,
    body: ShipmentDriveSyncStart,
    service: DriveService = Depends(get_drive_service),
) -> ShipmentDriveSyncStarted:
    return await service.start_sync(shipment_id, body)


@shipments_router.get(
    "/{shipment_id}/drive-sync",
    response_model=ShipmentDriveSyncsRead,
    dependencies=TRADE_READ,
    summary="The shipment's drive folders, uploads and saves waiting for approval",
    openapi_extra=screens("SHP-03"),
)
async def get_shipment_drive_sync(
    shipment_id: uuid.UUID, service: DriveService = Depends(get_drive_service)
) -> ShipmentDriveSyncsRead:
    return await service.get_syncs(shipment_id)


@shipments_router.patch(
    "/{shipment_id}/drive-sync/{sync_id}",
    response_model=ShipmentDriveSyncRead,
    dependencies=DOCUMENTS_WRITE,
    summary="Turn keep in sync on or off for a shipment's drive folder (proposes nothing)",
    openapi_extra=screens("SHP-03"),
)
async def update_shipment_drive_sync(
    shipment_id: uuid.UUID,
    sync_id: uuid.UUID,
    body: ShipmentDriveSyncUpdate,
    response: Response,
    if_match: Annotated[str | None, Header()] = None,
    service: DriveService = Depends(get_drive_service),
) -> ShipmentDriveSyncRead:
    read = await service.update_sync(
        shipment_id, sync_id, body, expected_version=parse_if_match(if_match)
    )
    response.headers["ETag"] = etag_for(read.version)
    return read


@documents_router.post(
    "/import-from-drive",
    response_model=DocumentUploadResult,
    status_code=status.HTTP_201_CREATED,
    dependencies=DOCUMENTS_WRITE,
    summary="Store a file picked on a connected drive as a document (scanned like any upload)",
    openapi_extra=screens("DOC-01"),
)
async def import_document_from_drive(
    body: DriveImport, service: DriveService = Depends(get_drive_import_service)
) -> DocumentUploadResult:
    return await service.import_file(body)


# Where app/api/v1/router.py includes this module's routers (#799).
ROUTER_ORDER: Final[int] = 1510
EXTRA_ROUTERS: Final[tuple[tuple[int, APIRouter], ...]] = (
    (1520, shipments_router),
    (1530, documents_router),
)
