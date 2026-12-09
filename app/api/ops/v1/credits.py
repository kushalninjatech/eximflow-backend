"""AI credits for platform operators (#711, ADR 0702): the top-up request queue, grants and
declines, direct top-ups and adjustments, a workspace's account and ledger, the rate card.
Behind the router-level operator guard; writes need role `operator`."""

from __future__ import annotations

import uuid
from typing import Annotated, Any

from fastapi import APIRouter, Depends, Header, Query, Response, status

from app.api.deps import get_session_factory
from app.api.ops.deps import get_operator
from app.core.ai_credits import CreditRequestStatus
from app.core.http import parse_if_match
from app.db.session import SessionMaker
from app.schemas.ai_credits_ops import (
    OpsCreditAccountRead,
    OpsCreditChange,
    OpsCreditEntryRead,
    OpsCreditRatesRead,
    OpsCreditRequestDecline,
    OpsCreditRequestGrant,
    OpsCreditRequestRead,
)
from app.schemas.platform_ops import Operator
from app.services.ai_credit_ops_service import AICreditOpsService

router = APIRouter()


def get_ai_credit_ops_service(
    sessions: SessionMaker = Depends(get_session_factory),
) -> AICreditOpsService:
    return AICreditOpsService(sessions)


Service = Annotated[AICreditOpsService, Depends(get_ai_credit_ops_service)]
Op = Annotated[Operator, Depends(get_operator)]

_WORKSPACE_ERRORS: dict[int | str, dict[str, Any]] = {
    404: {"description": "No such workspace, or no such request in it."}
}


@router.get(
    "/credits/requests",
    response_model=list[OpsCreditRequestRead],
    summary="List AI credit top-up requests across workspaces",
)
async def list_credit_requests(
    service: Service,
    status_: Annotated[CreditRequestStatus, Query(alias="status")] = CreditRequestStatus.OPEN,
    limit: Annotated[int, Query(ge=1, le=200)] = 100,
) -> list[OpsCreditRequestRead]:
    """Open requests oldest first (the queue), answered ones newest first."""
    return await service.list_requests(status_, limit=limit)


@router.post(
    "/workspaces/{tenant_id}/credit-requests/{request_id}/grant",
    response_model=OpsCreditRequestRead,
    summary="Grant an AI credit top-up request",
    responses={
        **_WORKSPACE_ERRORS,
        409: {"description": "The request was already answered (`credit_request_closed`)."},
        412: {"description": "`If-Match` is stale."},
        428: {"description": "`If-Match` is missing."},
    },
)
async def grant_credit_request(
    tenant_id: uuid.UUID,
    request_id: uuid.UUID,
    body: OpsCreditRequestGrant,
    operator: Op,
    service: Service,
    if_match: Annotated[str | None, Header()] = None,
) -> OpsCreditRequestRead:
    """Tops the workspace up by `amount` and marks the request granted."""
    return await service.grant_request(
        operator, tenant_id, request_id, body, expected_version=parse_if_match(if_match)
    )


@router.post(
    "/workspaces/{tenant_id}/credit-requests/{request_id}/decline",
    response_model=OpsCreditRequestRead,
    summary="Decline an AI credit top-up request",
    responses={
        **_WORKSPACE_ERRORS,
        409: {"description": "The request was already answered (`credit_request_closed`)."},
        412: {"description": "`If-Match` is stale."},
        428: {"description": "`If-Match` is missing."},
    },
)
async def decline_credit_request(
    tenant_id: uuid.UUID,
    request_id: uuid.UUID,
    body: OpsCreditRequestDecline,
    operator: Op,
    service: Service,
    if_match: Annotated[str | None, Header()] = None,
) -> OpsCreditRequestRead:
    """Marks the request declined with a note; no credits move."""
    return await service.decline_request(
        operator, tenant_id, request_id, body, expected_version=parse_if_match(if_match)
    )


@router.post(
    "/workspaces/{tenant_id}/credits",
    response_model=OpsCreditEntryRead,
    status_code=status.HTTP_201_CREATED,
    summary="Add or deduct AI credits for a workspace",
    responses={
        200: {"model": OpsCreditEntryRead, "description": "The same key again: the first entry."},
        400: {"description": "`credit_amount_invalid` or `idempotency_key_required`."},
        404: {"description": "No such workspace."},
        409: {"description": "`credits_would_go_negative`."},
    },
)
async def change_credits(
    tenant_id: uuid.UUID,
    body: OpsCreditChange,
    response: Response,
    operator: Op,
    service: Service,
    idempotency_key: Annotated[str | None, Header()] = None,
) -> OpsCreditEntryRead:
    """A top-up adds credits; an adjustment corrects the balance (a deduction is negative and
    can't take it below 0). Needs an `Idempotency-Key`; the same key again returns the first
    entry, whatever the body says (nothing is written)."""
    entry, created = await service.change(
        operator, tenant_id, body, idempotency_key=idempotency_key
    )
    if not created:
        response.status_code = status.HTTP_200_OK
    return entry


@router.get(
    "/workspaces/{tenant_id}/credits",
    response_model=OpsCreditAccountRead,
    summary="Read a workspace's AI credit account and recent ledger",
    responses=_WORKSPACE_ERRORS,
)
async def get_workspace_credits(
    tenant_id: uuid.UUID,
    service: Service,
    limit: Annotated[int, Query(ge=1, le=200)] = 50,
) -> OpsCreditAccountRead:
    return await service.account(tenant_id, limit=limit)


@router.get(
    "/credits/rates",
    response_model=OpsCreditRatesRead,
    summary="Read the AI credit rate card",
)
async def get_credit_rates(service: Service) -> OpsCreditRatesRead:
    """The rate in force per meter, and every rate row newest first."""
    return await service.rates()
