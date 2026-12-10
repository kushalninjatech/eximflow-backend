"""Tally screen (TLY-01) — thin: status, mapping, sync log and retry, bridge keys
(ADR 0115-0117). Bridge-facing routes are in `tally_bridge.py`."""

from __future__ import annotations

import uuid
from typing import Annotated, Final, Literal

from fastapi import APIRouter, Body, Depends, Header, Query, Response, status

from app.api.deps import get_queue, get_tally_service, require, require_any
from app.api.ratelimits import sensitive_action_limit
from app.api.screens import screens
from app.clients.queue.base import TaskQueue
from app.core.http import etag_for, parse_if_match
from app.core.permissions import Permission
from app.core.tally_constants import SyncKind, SyncSource, TallyReviewStatus, TallySyncStatus
from app.schemas.pagination import Page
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
    TallyReviewRead,
    TallyReviewResolve,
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
    status_: Annotated[TallySyncStatus | None, Query(alias="status")] = None,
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


# --- #675 tally read-back (ADR 0733)
@router.get("/reviews", response_model=Page[TallyReviewRead], dependencies=READ, openapi_extra=TLY)
async def list_tally_reviews(
    status_: Annotated[TallyReviewStatus, Query(alias="status")] = TallyReviewStatus.OPEN,
    kind: Literal["ledger", "stock_item"] | None = None,
    cursor: str | None = None,
    limit: Limit = None,
    service: TallyService = Depends(get_tally_service),
) -> Page[TallyReviewRead]:
    """Names read back from Tally that a person decides on: several matches, or a linked name
    that is gone from Tally. Newest first."""
    return await service.reviews(status=status_, kind=kind, cursor=cursor, limit=limit)


@router.post(
    "/reviews/{tally_review_id}/resolve",
    response_model=TallyReviewRead,
    dependencies=MAP,
    openapi_extra=TLY,
)
async def resolve_tally_review(
    tally_review_id: uuid.UUID,
    body: TallyReviewResolve,
    service: TallyService = Depends(get_tally_service),
) -> TallyReviewRead:
    """`link` a party or product (`party_id`/`product_id`), or point a missing link at a name that
    is in Tally (`tally_name`); or `ignore` the name."""
    return await service.resolve_review(tally_review_id, body)


# --- end #675


# --- #29 sync now
@router.post(
    "/sync",
    response_model=TallyStatusRead,
    responses={status.HTTP_202_ACCEPTED: {"model": TallyStatusRead}},
    dependencies=MAP,
    # The plan's `POST …/sync` (SET-13) also matches this path, so it carries both screens.
    openapi_extra=screens("SET-13", "TLY-01"),
    operation_id="sync_tally_now",
    summary="Queue everything not yet in Tally",
)
async def sync_tally_now(
    response: Response,
    service: TallyService = Depends(get_tally_service),
    queue: TaskQueue = Depends(get_queue),
) -> TallyStatusRead:
    """Queue every finalised invoice, credit/debit note and payment from the mapping's start date
    that is not in the sync log yet. Up to 500 records are queued in the request (200); more are
    left to a worker (202), and a second click while that run waits queues nothing new."""
    result, queued = await service.sync_now(queue)
    if queued:
        response.status_code = status.HTTP_202_ACCEPTED
    return result


# --- end #29


# Where app/api/v1/router.py includes this module's routers (#799).
ROUTER_ORDER: Final[int] = 560
