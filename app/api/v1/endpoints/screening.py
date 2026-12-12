"""Sanctions and denied-party screening (ADRs 0234, 0235; screens PTY-10, SCR-01) — thin.

Reads need `master:read`; screening a party by hand `master:write`; clearing or confirming a match
`screening:decide` (owners and finance) with `If-Match` on the match.
"""

from __future__ import annotations

import uuid
from typing import Annotated, Final

from fastapi import APIRouter, Depends, Header, Query, Response, status

from app.api.deps import get_party_screening_service, require
from app.api.screens import screens
from app.core.http import etag_for, parse_if_match
from app.core.permissions import Permission
from app.core.screening_constants import ScreeningStatus
from app.schemas.pagination import Page
from app.schemas.screening import (
    MatchDecisionRequest,
    ScreeningDetail,
    ScreeningListsRead,
    ScreeningMatchRead,
    ScreeningRead,
)
from app.services.screening.service import PartyScreeningService

router = APIRouter(tags=["screening"])

READ = [Depends(require(Permission.MASTER_READ))]
WRITE = [Depends(require(Permission.MASTER_WRITE))]
DECIDE = [Depends(require(Permission.SCREENING_DECIDE))]
Limit = Annotated[int | None, Query(ge=1, le=200)]


@router.get(
    "/screening-lists",
    response_model=ScreeningListsRead,
    dependencies=READ,
    openapi_extra=screens("SCR-01"),
)
async def list_screening_lists(
    service: PartyScreeningService = Depends(get_party_screening_service),
) -> ScreeningListsRead:
    """The official lists screened against: publisher, licence, whether this deployment
    refreshes it, and the current version."""
    return await service.lists()


@router.get(
    "/screenings",
    response_model=Page[ScreeningRead],
    dependencies=READ,
    openapi_extra=screens("SCR-01"),
)
async def list_screenings(
    party_id: uuid.UUID | None = None,
    status: ScreeningStatus | None = None,
    unresolved: Annotated[
        bool,
        Query(
            description="Only parties whose latest screening holds their records "
            "(undecided or confirmed matches)."
        ),
    ] = False,
    latest_only: Annotated[bool, Query(description="Only each party's latest screening.")] = False,
    cursor: str | None = None,
    limit: Limit = None,
    service: PartyScreeningService = Depends(get_party_screening_service),
) -> Page[ScreeningRead]:
    """The screening log across parties, newest first."""
    return await service.list(
        party_id=party_id,
        status=status,
        unresolved=unresolved,
        latest_only=latest_only,
        cursor=cursor,
        limit=limit,
    )


@router.get(
    "/screenings/{screening_id}",
    response_model=ScreeningDetail,
    dependencies=READ,
    openapi_extra=screens("PTY-10", "SCR-01"),
)
async def get_screening(
    screening_id: uuid.UUID, service: PartyScreeningService = Depends(get_party_screening_service)
) -> ScreeningDetail:
    """One screening with its matches; each names its list and version."""
    return await service.get(screening_id)


@router.get(
    "/parties/{party_id}/screenings",
    response_model=Page[ScreeningRead],
    dependencies=READ,
    openapi_extra=screens("PTY-10", "SCR-01"),
)
async def list_party_screenings(
    party_id: uuid.UUID,
    cursor: str | None = None,
    limit: Limit = None,
    service: PartyScreeningService = Depends(get_party_screening_service),
) -> Page[ScreeningRead]:
    """A party's screening log, newest first."""
    return await service.party_screenings(party_id, cursor=cursor, limit=limit)


@router.post(
    "/parties/{party_id}/screenings",
    response_model=ScreeningDetail,
    status_code=status.HTTP_201_CREATED,
    dependencies=WRITE,
    openapi_extra=screens("PTY-10", "SCR-01"),
)
async def screen_party(
    party_id: uuid.UUID, service: PartyScreeningService = Depends(get_party_screening_service)
) -> ScreeningDetail:
    """Screen the party now against the current version of every loaded list; 409 `no_lists`
    when none is loaded."""
    return await service.screen_by_hand(party_id)


@router.post(
    "/screening-matches/{screening_match_id}/decide",
    response_model=ScreeningMatchRead,
    dependencies=DECIDE,
    openapi_extra=screens("PTY-10", "SCR-01"),
)
async def decide_screening_match(
    screening_match_id: uuid.UUID,
    body: MatchDecisionRequest,
    response: Response,
    if_match: Annotated[str | None, Header()] = None,
    service: PartyScreeningService = Depends(get_party_screening_service),
) -> ScreeningMatchRead:
    """Clear (not the listed party: releases the hold), confirm (it is: the hold stays) or, for
    owners, authorise (it is, but the trade is permitted under `authorisation_reference`:
    releases the hold) a match, with a reason. Audited."""
    match = await service.decide(
        screening_match_id, body, expected_version=parse_if_match(if_match)
    )
    response.headers["ETag"] = etag_for(match.version)
    return match


# Where app/api/v1/router.py includes this module's routers (#799).
ROUTER_ORDER: Final[int] = 180
