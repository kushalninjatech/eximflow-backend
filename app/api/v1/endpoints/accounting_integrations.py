"""Accounting page (SET-13, like TLY-01) for Zoho Books, Xero and QuickBooks Online — thin:
status, connect (OAuth) and its callback, disconnect, the provider's names, the mapping, the
sync log and retry (ADR 0395)."""

from __future__ import annotations

import uuid
from typing import Annotated, Final

from fastapi import APIRouter, BackgroundTasks, Depends, Header, Query, Request, Response, status
from fastapi.responses import RedirectResponse

from app.api.deps import get_accounting_oauth_callback, get_accounting_service, require
from app.api.ratelimits import sensitive_action_limit, webhook_limit
from app.api.screens import screens
from app.core.accounting_constants import AccountingSyncStatus
from app.core.http import etag_for, parse_if_match
from app.core.permissions import Permission
from app.schemas.accounting import (
    AccountingConnectRead,
    AccountingMappingsRead,
    AccountingMappingsUpdate,
    AccountingOptionsRead,
    AccountingStatusRead,
    AccountingSyncItemRead,
    AccountingSyncLogPage,
)
from app.services.accounting.service import (
    AccountingOAuthCallback,
    AccountingService,
    parse_provider,
)

router = APIRouter(prefix="/integrations/accounting", tags=["integrations"])

SET = screens("SET-13")
# The plan also maps the mapping write and the log to TLY-01, whose components they reuse.
SET_TLY = screens("SET-13", "TLY-01")
# Status and the log show what was booked: people who read finance.
READ = [Depends(require(Permission.FINANCE_READ))]
# Connecting books, choosing what money is posted to and re-sending: integration managers.
MANAGE = [Depends(require(Permission.INTEGRATIONS_MANAGE))]
CONNECT = [*MANAGE, Depends(sensitive_action_limit("accounting_connect"))]
Limit = Annotated[int | None, Query(ge=1, le=200)]
CALLBACK = "accounting_oauth_callback"


@router.get(
    "/{provider}",
    response_model=AccountingStatusRead,
    dependencies=READ,
    openapi_extra=SET,
)
async def get_accounting_status(
    provider: str, service: AccountingService = Depends(get_accounting_service)
) -> AccountingStatusRead:
    """Connection status, entries waiting, failed and sent today, and the last success."""
    return await service.status(parse_provider(provider))


@router.post(
    "/{provider}/connect",
    response_model=AccountingConnectRead,
    dependencies=CONNECT,
    openapi_extra=SET,
)
async def connect_accounting(
    provider: str,
    request: Request,
    service: AccountingService = Depends(get_accounting_service),
) -> AccountingConnectRead:
    """The provider's sign-in page to send the browser to (valid for 10 minutes, once)."""
    key = parse_provider(provider)
    redirect_uri = str(request.url_for(CALLBACK, provider=key.value))
    return await service.connect(key, redirect_uri=redirect_uri)


@router.get(
    "/{provider}/callback",
    response_class=RedirectResponse,
    status_code=status.HTTP_302_FOUND,
    dependencies=[Depends(webhook_limit("accounting_oauth"))],
    openapi_extra=SET,
    name=CALLBACK,
)
async def accounting_oauth_callback(
    provider: str,
    request: Request,
    code: Annotated[str | None, Query(max_length=4096)] = None,
    state: Annotated[str | None, Query(max_length=4096)] = None,
    error: Annotated[str | None, Query(max_length=200)] = None,
    callback: AccountingOAuthCallback = Depends(get_accounting_oauth_callback),
) -> RedirectResponse:
    """Where the provider sends the browser back (no sign-in: the state names the workspace).
    Redirects to the accounting page with `?connected=1` or `?error=<code>`."""
    target = await callback.complete(
        provider,
        code=code,
        state=state,
        error=error,
        redirect_uri=str(request.url_for(CALLBACK, provider=provider)),
    )
    return RedirectResponse(target, status_code=status.HTTP_302_FOUND)


@router.delete(
    "/{provider}",
    status_code=status.HTTP_204_NO_CONTENT,
    dependencies=MANAGE,
    openapi_extra=SET,
)
async def disconnect_accounting(
    provider: str,
    background: BackgroundTasks,
    service: AccountingService = Depends(get_accounting_service),
) -> Response:
    """Stop syncing and forget the sign-in; the sync log stays. The tokens are revoked at the
    provider after the change is saved (best effort)."""
    pending = await service.disconnect(parse_provider(provider))
    if pending is not None:
        background.add_task(service.revoke, pending)
    return Response(status_code=status.HTTP_204_NO_CONTENT)


@router.get(
    "/{provider}/options",
    response_model=AccountingOptionsRead,
    dependencies=MANAGE,
    openapi_extra=SET,
)
async def list_accounting_options(
    provider: str, service: AccountingService = Depends(get_accounting_service)
) -> AccountingOptionsRead:
    """Accounts, tax rates and items in the connected books, to map to."""
    return await service.options(parse_provider(provider))


@router.get(
    "/{provider}/mappings",
    response_model=AccountingMappingsRead,
    dependencies=READ,
    openapi_extra=SET_TLY,
)
async def get_accounting_mappings(
    provider: str,
    response: Response,
    service: AccountingService = Depends(get_accounting_service),
) -> AccountingMappingsRead:
    """The mapping and what sending still needs. `ETag` for PUT."""
    mappings = await service.mappings(parse_provider(provider))
    response.headers["ETag"] = etag_for(mappings.version)
    return mappings


@router.put(
    "/{provider}/mappings",
    response_model=AccountingMappingsRead,
    dependencies=MANAGE,
    openapi_extra=SET_TLY,
)
async def set_accounting_mappings(
    provider: str,
    body: AccountingMappingsUpdate,
    response: Response,
    if_match: Annotated[str | None, Header()] = None,
    service: AccountingService = Depends(get_accounting_service),
) -> AccountingMappingsRead:
    """Replace the mapping. Entries that waited for a mapping are queued again."""
    key = parse_provider(provider)
    mappings = await service.set_mappings(key, body, expected_version=parse_if_match(if_match))
    response.headers["ETag"] = etag_for(mappings.version)
    return mappings


@router.get(
    "/{provider}/sync-log",
    response_model=AccountingSyncLogPage,
    dependencies=READ,
    openapi_extra=SET_TLY,
)
async def list_accounting_sync_log(
    provider: str,
    status_: Annotated[AccountingSyncStatus | None, Query(alias="status")] = None,
    cursor: str | None = None,
    limit: Limit = None,
    service: AccountingService = Depends(get_accounting_service),
) -> AccountingSyncLogPage:
    """Everything sent (or waiting to be sent) to the books, newest first."""
    return await service.sync_log(
        parse_provider(provider), status=status_, cursor=cursor, limit=limit
    )


@router.post(
    "/{provider}/sync-log/{accounting_sync_item_id}/retry",
    response_model=AccountingSyncItemRead,
    dependencies=MANAGE,
    openapi_extra=SET,
)
async def retry_accounting_sync_item(
    provider: str,
    accounting_sync_item_id: uuid.UUID,
    service: AccountingService = Depends(get_accounting_service),
) -> AccountingSyncItemRead:
    """Send a failed or waiting entry again (after fixing what its message says)."""
    return await service.retry(parse_provider(provider), accounting_sync_item_id)


# Where app/api/v1/router.py includes this module's routers (#799).
ROUTER_ORDER: Final[int] = 1660
