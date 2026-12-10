"""Onboarding import review (IMX-05, #690, ADR 0724) — thin. Every route needs `master:write`;
accepting a kind also needs the permission its manual entry needs (checked by the service)."""

from __future__ import annotations

import uuid
from typing import Annotated, Final

from fastapi import APIRouter, Depends, Header, Query, Response

from app.api.deps import get_onboarding_review_service, require
from app.api.screens import screens
from app.core.http import etag_for
from app.core.onboarding_constants import ProposalKind, ProposalStatus
from app.core.permissions import Permission
from app.schemas.onboarding_import import OnboardingProposalRead
from app.schemas.onboarding_review import (
    DecideResults,
    ProposalAccept,
    ProposalEdit,
    ProposalsDecide,
)
from app.schemas.pagination import Page
from app.services.onboarding_review_service import OnboardingReviewService

router = APIRouter(
    prefix="/onboarding-imports",
    tags=["onboarding import"],
    dependencies=[Depends(require(Permission.MASTER_WRITE))],
)

SCREENS = screens("IMX-05")
Service = Annotated[OnboardingReviewService, Depends(get_onboarding_review_service)]
IfMatch = Annotated[str | None, Header()]


@router.get(
    "/{onboarding_import_id}/proposals",
    response_model=Page[OnboardingProposalRead],
    summary="Proposed records of an import",
    openapi_extra=SCREENS,
)
async def list_onboarding_proposals(
    onboarding_import_id: uuid.UUID,
    service: Service,
    kind: ProposalKind | None = None,
    status: Annotated[
        ProposalStatus | None,
        Query(description="proposed, created, linked or rejected (default: all four)."),
    ] = None,
    has_errors: bool | None = None,
    duplicates: Annotated[
        bool | None, Query(description="Only proposals that duplicate an existing record.")
    ] = None,
    cursor: str | None = None,
    limit: Annotated[int | None, Query(ge=1, le=200)] = None,
) -> Page[OnboardingProposalRead]:
    """By kind, then the most often seen first, with evidence and duplicate warnings. Bank
    numbers are masked without `bank:reveal`."""
    return await service.list(
        onboarding_import_id,
        kind=kind,
        status=status,
        has_errors=has_errors,
        duplicates=duplicates,
        cursor=cursor,
        limit=limit,
    )


@router.post(
    "/{onboarding_import_id}/proposals/decide",
    response_model=DecideResults,
    summary="Accept or reject many proposed records",
    openapi_extra=SCREENS,
)
async def decide_onboarding_proposals(
    onboarding_import_id: uuid.UUID, body: ProposalsDecide, service: Service
) -> DecideResults:
    """Up to 200 ids; each is decided on its own (one refused proposal doesn't undo the others)
    and reported in request order."""
    return await service.decide(onboarding_import_id, body)


@router.get(
    "/{onboarding_import_id}/proposals/{proposal_id}",
    response_model=OnboardingProposalRead,
    summary="One proposed record",
    openapi_extra=SCREENS,
)
async def get_onboarding_proposal(
    onboarding_import_id: uuid.UUID, proposal_id: uuid.UUID, response: Response, service: Service
) -> OnboardingProposalRead:
    proposal = await service.get(onboarding_import_id, proposal_id)
    response.headers["ETag"] = etag_for(proposal.version)
    return proposal


@router.patch(
    "/{onboarding_import_id}/proposals/{proposal_id}",
    response_model=OnboardingProposalRead,
    summary="Change a proposed record's values",
    openapi_extra=SCREENS,
)
async def edit_onboarding_proposal(
    onboarding_import_id: uuid.UUID,
    proposal_id: uuid.UUID,
    body: ProposalEdit,
    response: Response,
    service: Service,
    if_match: IfMatch = None,
) -> OnboardingProposalRead:
    """`null` or `""` clears a value. The proposal is checked again; `If-Match` required."""
    proposal = await service.edit(onboarding_import_id, proposal_id, body, if_match=if_match)
    response.headers["ETag"] = etag_for(proposal.version)
    return proposal


@router.post(
    "/{onboarding_import_id}/proposals/{proposal_id}/accept",
    response_model=OnboardingProposalRead,
    summary="Accept a proposed record",
    openapi_extra=SCREENS,
)
async def accept_onboarding_proposal(
    onboarding_import_id: uuid.UUID,
    proposal_id: uuid.UUID,
    response: Response,
    service: Service,
    body: ProposalAccept | None = None,
    if_match: IfMatch = None,
) -> OnboardingProposalRead:
    """Creates the record as manual entry does, or links the proposal to the existing record it
    duplicates (`as_new` creates a new one anyway). `If-Match` required."""
    proposal = await service.accept(
        onboarding_import_id, proposal_id, body or ProposalAccept(), if_match=if_match
    )
    response.headers["ETag"] = etag_for(proposal.version)
    return proposal


@router.post(
    "/{onboarding_import_id}/proposals/{proposal_id}/reject",
    response_model=OnboardingProposalRead,
    summary="Reject a proposed record",
    openapi_extra=SCREENS,
)
async def reject_onboarding_proposal(
    onboarding_import_id: uuid.UUID,
    proposal_id: uuid.UUID,
    response: Response,
    service: Service,
    if_match: IfMatch = None,
) -> OnboardingProposalRead:
    """Nothing is created. `If-Match` required."""
    proposal = await service.reject(onboarding_import_id, proposal_id, if_match=if_match)
    response.headers["ETag"] = etag_for(proposal.version)
    return proposal


# Where app/api/v1/router.py includes this module's routers (#799).
ROUTER_ORDER: Final[int] = 1780
