"""Duty-relief licences (ADR 0376, LIC-01 to LIC-03) — thin.

An authorisation under a pack's relief programme with its import entitlements and the declaration
lines linked to it. Reads need `trade:read` or `finance:read` (values only with `finance:read`);
writes need `finance:write`. Nothing is filed with an authority.
"""

from __future__ import annotations

import uuid
from datetime import date
from typing import Annotated, Final

from fastapi import APIRouter, Depends, Header, Query, Request, Response, status

from app.api.deps import get_idempotency_service, get_licence_service, require, require_any
from app.api.screens import screens
from app.core.http import etag_for, parse_if_match
from app.core.permissions import Permission
from app.schemas.licence import (
    LicenceCreate,
    LicenceDeclarationLink,
    LicenceLinkCreate,
    LicenceLinkRead,
    LicenceRead,
    LicenceTransition,
    LicenceUpdate,
    ReliefStatus,
)
from app.schemas.pagination import Page
from app.services.idempotency_service import IdempotencyService
from app.services.licence_service import LicenceService

READ = [Depends(require_any(Permission.TRADE_READ, Permission.FINANCE_READ))]
WRITE = [Depends(require(Permission.FINANCE_WRITE))]
# The plan's row for `/licences` maps the list, the record and the link dialog together.
SCREENS = screens("LIC-01", "LIC-02", "LIC-03")
CLOSING_SCREENS = screens("LIC-02", "LIC-03")
ITEM = "/{licence_id}"

Limit = Annotated[int | None, Query(ge=1, le=200)]
IfMatch = Annotated[str | None, Header()]
IdemKey = Annotated[str | None, Header()]
Service = Annotated[LicenceService, Depends(get_licence_service)]

router = APIRouter(prefix="/licences", tags=["licences"])


@router.get(
    "",
    response_model=Page[LicenceRead],
    dependencies=READ,
    summary="Duty-relief licences, earliest export obligation first",
    openapi_extra=SCREENS,
)
async def list_licences(
    service: Service,
    status_: Annotated[list[ReliefStatus] | None, Query(alias="status")] = None,
    pack_code: Annotated[str | None, Query(max_length=8)] = None,
    programme_code: Annotated[str | None, Query(max_length=48)] = None,
    due_before: Annotated[
        date | None, Query(description="Only licences whose export obligation is due by this date")
    ] = None,
    cursor: str | None = None,
    limit: Limit = None,
) -> Page[LicenceRead]:
    return await service.list(
        statuses=status_,
        pack_code=pack_code,
        programme_code=programme_code,
        due_before=due_before,
        cursor=cursor,
        limit=limit,
    )


@router.post(
    "",
    response_model=LicenceRead,
    status_code=status.HTTP_201_CREATED,
    dependencies=WRITE,
    summary="Record a duty-relief authorisation with its import entitlements",
    openapi_extra=SCREENS,
)
async def create_licence(
    body: LicenceCreate,
    request: Request,
    response: Response,
    service: Service,
    idempotency: IdempotencyService = Depends(get_idempotency_service),
    idempotency_key: IdemKey = None,
) -> LicenceRead:
    """The programme must be a relief programme of the pack (422 `programme_not_relief`). Relief
    claims already naming the authorisation number are linked."""
    result = await idempotency.run(
        idempotency_key,
        method="POST",
        path=request.url.path,
        body=body,
        status=status.HTTP_201_CREATED,
        call=lambda: service.create(body),
        model=LicenceRead,
    )
    response.headers["ETag"] = etag_for(result.version)
    return result


@router.get(
    ITEM,
    response_model=LicenceRead,
    dependencies=READ,
    summary="A licence: entitlements against use, obligation against fulfilment",
    openapi_extra=SCREENS,
)
async def get_licence(licence_id: uuid.UUID, response: Response, service: Service) -> LicenceRead:
    result = await service.get(licence_id)
    response.headers["ETag"] = etag_for(result.version)
    return result


@router.patch(
    ITEM,
    response_model=LicenceRead,
    dependencies=WRITE,
    summary="Edit a licence's dates, values, notes or (while unused) items",
    openapi_extra=SCREENS,
)
async def update_licence(
    licence_id: uuid.UUID,
    body: LicenceUpdate,
    response: Response,
    service: Service,
    if_match: IfMatch = None,
) -> LicenceRead:
    result = await service.update(licence_id, body, expected_version=parse_if_match(if_match))
    response.headers["ETag"] = etag_for(result.version)
    return result


@router.delete(
    ITEM,
    status_code=status.HTTP_204_NO_CONTENT,
    dependencies=WRITE,
    summary="Archive a licence with nothing linked",
    openapi_extra=SCREENS,
)
async def archive_licence(
    licence_id: uuid.UUID, service: Service, if_match: IfMatch = None
) -> None:
    await service.archive(licence_id, expected_version=parse_if_match(if_match))


@router.get(
    f"{ITEM}/links",
    response_model=Page[LicenceLinkRead],
    dependencies=READ,
    summary="The import and export lines linked to a licence",
    openapi_extra=SCREENS,
)
async def list_licence_links(
    licence_id: uuid.UUID,
    service: Service,
    cursor: str | None = None,
    limit: Limit = None,
) -> Page[LicenceLinkRead]:
    return await service.list_links(licence_id, cursor=cursor, limit=limit)


@router.post(
    f"{ITEM}/links",
    response_model=LicenceRead,
    status_code=status.HTTP_201_CREATED,
    dependencies=WRITE,
    summary="Link a bill of entry or export declaration line to a licence",
    openapi_extra=SCREENS,
)
async def create_licence_link(
    licence_id: uuid.UUID,
    body: LicenceLinkCreate,
    response: Response,
    service: Service,
    if_match: IfMatch = None,
) -> LicenceRead:
    """Imports name the item they use; quantities convert to its unit (422
    `unit_not_convertible`). Going past the entitlement is accepted and flagged
    `over_entitlement`."""
    result = await service.add_link(licence_id, body, expected_version=parse_if_match(if_match))
    response.headers["ETag"] = etag_for(result.version)
    return result


@router.delete(
    f"{ITEM}/links/{{link_id}}",
    response_model=LicenceRead,
    dependencies=WRITE,
    summary="Remove a manually or declaration-linked line from a licence",
    # Not in the API plan's `/licences` row yet: no x-screens until the plan maps it.
)
async def delete_licence_link(
    licence_id: uuid.UUID,
    link_id: uuid.UUID,
    response: Response,
    service: Service,
    if_match: IfMatch = None,
) -> LicenceRead:
    """Lines that follow a relief claim change with the claim (409 `link_from_claim`)."""
    result = await service.remove_link(
        licence_id, link_id, expected_version=parse_if_match(if_match)
    )
    response.headers["ETag"] = etag_for(result.version)
    return result


@router.post(
    f"{ITEM}/links/from-declaration",
    response_model=LicenceRead,
    status_code=status.HTTP_201_CREATED,
    dependencies=WRITE,
    summary="Link lines of a filed customs declaration to a licence",
    openapi_extra=CLOSING_SCREENS,
)
async def link_licence_declaration(
    licence_id: uuid.UUID,
    body: LicenceDeclarationLink,
    response: Response,
    service: Service,
    if_match: IfMatch = None,
) -> LicenceRead:
    """Each line becomes a `declaration` link with the line's own value: an export declaration's
    lines discharge the obligation, an import declaration's debit `item_id`. Another currency is
    422 `link_currency_mismatch` (never converted); a declaration not yet filed is 422
    `declaration_not_final`."""
    result = await service.link_declaration(
        licence_id, body, expected_version=parse_if_match(if_match)
    )
    response.headers["ETag"] = etag_for(result.version)
    return result


@router.post(
    f"{ITEM}/transitions",
    response_model=LicenceRead,
    dependencies=WRITE,
    summary="Record the closing application, then the authority's closing",
    openapi_extra=CLOSING_SCREENS,
)
async def transition_licence(
    licence_id: uuid.UUID,
    body: LicenceTransition,
    response: Response,
    service: Service,
    if_match: IfMatch = None,
) -> LicenceRead:
    """`closure_applied` from an open licence, `closed` only after it; the reference is the
    authority's. Anything else is 409 `invalid_transition`. Nothing is filed with the authority."""
    result = await service.transition(licence_id, body, expected_version=parse_if_match(if_match))
    response.headers["ETag"] = etag_for(result.version)
    return result


# Where app/api/v1/router.py includes this module's routers (#799).
ROUTER_ORDER: Final[int] = 1130
