"""Tally screen (TLY-01) — thin: status, mapping, sync log and retry, bridge keys
(ADR 0115-0117). Bridge-facing routes are in `tally_bridge.py`."""

from __future__ import annotations

import uuid
from typing import Annotated

from fastapi import APIRouter, Body, Depends, Header, Query, Response, status

from app.api.deps import get_tally_service, require, require_any
from app.api.ratelimits import sensitive_action_limit
from app.api.screens import screens
from app.core.http import etag_for, parse_if_match
from app.core.permissions import Permission
from app.core.tally_constants import SyncKind, SyncSource, SyncStatus
from app.schemas.tally import (
    BridgeKeyCreate,
    BridgeKeyCreated,
    BridgeKeyPage,
    BridgeKeyRead,
    BridgeKeyRotate,
    MappingsRead,
    MappingsUpdate,
    MastersRefreshRead,
    RetryRequest,
    SyncItemRead,
    SyncLogPage,
    TallyStatusRead,
)
from app.services.tally.service import TallyService

router = APIRouter(prefix="/integrations/tally", tags=["tally"])

TLY = screens("TLY-01")
# Amounts posted to the books: people who read finance.
READ = [Depends(require(Permission.FINANCE_READ))]
# The mapping decides which ledgers money is posted to: owners and finance.
MAP = [Depends(require(Permission.FINANCE_WRITE))]
RETRY = [Depends(require_any(Permission.FINANCE_WRITE, Permission.INTEGRATIONS_MANAGE))]
# Bridge keys are credentials (ADR 0066): owners and admins, rate limited.
KEYS = [Depends(require(Permission.INTEGRATIONS_MANAGE))]
KEYS_WRITE = [*KEYS, Depends(sensitive_action_limit("tally_bridge_keys"))]
Limit = Annotated[int | None, Query(ge=1, le=200)]


@router.get("", response_model=TallyStatusRead, dependencies=READ, openapi_extra=TLY)
async def get_tally_status(
    service: TallyService = Depends(get_tally_service),
) -> TallyStatusRead:
    """Bridge last seen, its companies, queued/failed counts and mappings still missing."""
    return await service.status()


@router.get("/mappings", response_model=MappingsRead, dependencies=READ, openapi_extra=TLY)
async def get_tally_mappings(
    response: Response, service: TallyService = Depends(get_tally_service)
) -> MappingsRead:
    """The ledger mapping, with the names Tally last exported to pick from. `ETag` for PUT."""
    mappings = await service.mappings()
    response.headers["ETag"] = etag_for(mappings.version)
    return mappings


@router.put("/mappings", response_model=MappingsRead, dependencies=MAP, openapi_extra=TLY)
async def set_tally_mappings(
    body: MappingsUpdate,
    response: Response,
    if_match: Annotated[str | None, Header()] = None,
    service: TallyService = Depends(get_tally_service),
) -> MappingsRead:
    """Replace the mapping (send `If-Match: W/"0"` the first time). Entries that waited for a
    mapping or an exchange rate are queued again."""
    mappings = await service.update_mappings(body, expected_version=parse_if_match(if_match))
    response.headers["ETag"] = etag_for(mappings.version)
    return mappings


@router.get("/sync-log", response_model=SyncLogPage, dependencies=READ, openapi_extra=TLY)
async def list_tally_sync_log(
    status_: Annotated[SyncStatus | None, Query(alias="status")] = None,
    kind: SyncKind | None = None,
    source_type: SyncSource | None = None,
    source_id: uuid.UUID | None = None,
    cursor: str | None = None,
    limit: Limit = None,
    service: TallyService = Depends(get_tally_service),
) -> SyncLogPage:
    """Everything sent (or waiting to be sent) to Tally, newest first."""
    return await service.sync_log(
        status=status_,
        kind=kind,
        source_type=source_type,
        source_id=source_id,
        cursor=cursor,
        limit=limit,
    )


@router.get(
    "/sync-log/{tally_sync_item_id}",
    response_model=SyncItemRead,
    dependencies=READ,
    openapi_extra=TLY,
)
async def get_tally_sync_item(
    tally_sync_item_id: uuid.UUID, service: TallyService = Depends(get_tally_service)
) -> SyncItemRead:
    return await service.get_item(tally_sync_item_id)


@router.post(
    "/sync-log/{tally_sync_item_id}/retry",
    response_model=SyncItemRead,
    dependencies=RETRY,
    openapi_extra=TLY,
)
async def retry_tally_sync_item(
    tally_sync_item_id: uuid.UUID,
    body: Annotated[RetryRequest | None, Body()] = None,
    service: TallyService = Depends(get_tally_service),
) -> SyncItemRead:
    """Send a failed entry again (after fixing what its message says), or, for an entry whose
    outcome is unknown, `{confirm_in_tally: true}` once a person found it in Tally."""
    return await service.retry(tally_sync_item_id, body or RetryRequest())


@router.post(
    "/masters/refresh",
    response_model=MastersRefreshRead,
    status_code=status.HTTP_202_ACCEPTED,
    dependencies=RETRY,
    openapi_extra=TLY,
)
async def refresh_tally_masters(
    service: TallyService = Depends(get_tally_service),
) -> MastersRefreshRead:
    """Ask the bridge to read ledger, group, voucher type and stock item names from Tally."""
    return await service.refresh_masters()


@router.get("/bridge-keys", response_model=BridgeKeyPage, dependencies=KEYS, openapi_extra=TLY)
async def list_tally_bridge_keys(
    cursor: str | None = None,
    limit: Limit = None,
    service: TallyService = Depends(get_tally_service),
) -> BridgeKeyPage:
    return await service.list_keys(cursor=cursor, limit=limit)


@router.post(
    "/bridge-keys",
    response_model=BridgeKeyCreated,
    status_code=status.HTTP_201_CREATED,
    dependencies=KEYS_WRITE,
    openapi_extra=TLY,
)
async def create_tally_bridge_key(
    body: BridgeKeyCreate, service: TallyService = Depends(get_tally_service)
) -> BridgeKeyCreated:
    """A key for the bridge, shown once (`token`); EximFlow keeps only its hash."""
    return await service.create_key(body)


@router.post(
    "/bridge-keys/{bridge_key_id}/rotate",
    response_model=BridgeKeyCreated,
    status_code=status.HTTP_201_CREATED,
    dependencies=KEYS_WRITE,
    openapi_extra=TLY,
)
async def rotate_tally_bridge_key(
    bridge_key_id: uuid.UUID,
    body: Annotated[BridgeKeyRotate | None, Body()] = None,
    service: TallyService = Depends(get_tally_service),
) -> BridgeKeyCreated:
    """A new key (shown once); the old one keeps working for `overlap_hours` (default 24)."""
    return await service.rotate_key(bridge_key_id, body or BridgeKeyRotate())


@router.post(
    "/bridge-keys/{bridge_key_id}/revoke",
    response_model=BridgeKeyRead,
    dependencies=KEYS_WRITE,
    openapi_extra=TLY,
)
async def revoke_tally_bridge_key(
    bridge_key_id: uuid.UUID, service: TallyService = Depends(get_tally_service)
) -> BridgeKeyRead:
    """Stops the key at once."""
    return await service.revoke_key(bridge_key_id)
