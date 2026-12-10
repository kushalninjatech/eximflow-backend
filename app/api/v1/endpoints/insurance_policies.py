"""Insurance policies — thin endpoints (ADR 0354, INS-01). Policies hold commercial terms:
`finance:read` to read, `finance:write` to write; restoring is for workspace owners and admins
(`finance:read` + `records:archived`, a deliberate exception to the write rule: ADR 0354 #5)."""

from __future__ import annotations

import uuid
from typing import Annotated, Final

from fastapi import APIRouter, Depends, Header, Query, Request, Response, status

from app.api.deps import get_idempotency_service, get_insurance_policy_service, require
from app.api.screens import screens
from app.core.http import etag_for, parse_if_match
from app.core.insurance_constants import PolicyKind, PolicyStatus
from app.core.permissions import Permission
from app.schemas.insurance import (
    InsurancePolicyCreate,
    InsurancePolicyPage,
    InsurancePolicyRead,
    InsurancePolicyUpdate,
)
from app.services.idempotency_service import IdempotencyService
from app.services.insurance_policy_service import InsurancePolicyService

router = APIRouter(prefix="/insurance-policies", tags=["insurance"])

READ = [Depends(require(Permission.FINANCE_READ))]
WRITE = [Depends(require(Permission.FINANCE_WRITE))]
RESTORE = [
    Depends(require(Permission.FINANCE_READ)),
    Depends(require(Permission.RECORDS_ARCHIVED)),
]

Service = Annotated[InsurancePolicyService, Depends(get_insurance_policy_service)]
IfMatch = Annotated[str | None, Header()]


@router.get(
    "",
    response_model=InsurancePolicyPage,
    dependencies=READ,
    summary="List insurance policies",
    openapi_extra=screens("INS-01"),
)
async def list_insurance_policies(
    service: Service,
    q: Annotated[str | None, Query(max_length=100, description="Policy number or insurer.")] = None,
    kind: PolicyKind | None = None,
    policy_status: Annotated[PolicyStatus | None, Query(alias="status")] = None,
    include_archived: Annotated[
        bool, Query(description="Also list archived policies (workspace admins).")
    ] = False,
    cursor: str | None = None,
    limit: Annotated[int | None, Query(ge=1, le=200)] = None,
) -> InsurancePolicyPage:
    return await service.list(
        q=q,
        kind=kind,
        status=policy_status,
        include_archived=include_archived,
        cursor=cursor,
        limit=limit,
    )


@router.post(
    "",
    response_model=InsurancePolicyRead,
    status_code=status.HTTP_201_CREATED,
    dependencies=WRITE,
    summary="Add an insurance policy",
    openapi_extra=screens("INS-01"),
)
async def create_insurance_policy(
    body: InsurancePolicyCreate,
    request: Request,
    response: Response,
    service: Service,
    idempotency: Annotated[IdempotencyService, Depends(get_idempotency_service)],
    idempotency_key: Annotated[str | None, Header()] = None,
) -> InsurancePolicyRead:
    policy = await idempotency.run(
        idempotency_key,
        method="POST",
        path=request.url.path,
        body=body,
        status=status.HTTP_201_CREATED,
        call=lambda: service.create(body),
        model=InsurancePolicyRead,
    )
    response.headers["ETag"] = etag_for(policy.version)
    return policy


@router.get(
    "/{policy_id}",
    response_model=InsurancePolicyRead,
    dependencies=READ,
    summary="Get an insurance policy",
    openapi_extra=screens("INS-01"),
)
async def get_insurance_policy(
    policy_id: uuid.UUID, response: Response, service: Service
) -> InsurancePolicyRead:
    policy = await service.get(policy_id)
    response.headers["ETag"] = etag_for(policy.version)
    return policy


@router.patch(
    "/{policy_id}",
    response_model=InsurancePolicyRead,
    dependencies=WRITE,
    summary="Change an insurance policy (the kind can't change)",
    openapi_extra=screens("INS-01"),
)
async def update_insurance_policy(
    policy_id: uuid.UUID,
    body: InsurancePolicyUpdate,
    response: Response,
    service: Service,
    if_match: IfMatch = None,
) -> InsurancePolicyRead:
    policy = await service.update(policy_id, body, expected_version=parse_if_match(if_match))
    response.headers["ETag"] = etag_for(policy.version)
    return policy


@router.delete(
    "/{policy_id}",
    status_code=status.HTTP_204_NO_CONTENT,
    dependencies=WRITE,
    summary="Archive an insurance policy",
    openapi_extra=screens("INS-01"),
)
async def archive_insurance_policy(
    policy_id: uuid.UUID, service: Service, if_match: IfMatch = None
) -> None:
    await service.archive(policy_id, expected_version=parse_if_match(if_match))


@router.post(
    "/{policy_id}/restore",
    response_model=InsurancePolicyRead,
    dependencies=RESTORE,
    summary="Restore an archived insurance policy",
    openapi_extra=screens("INS-01"),
)
async def restore_insurance_policy(
    policy_id: uuid.UUID, response: Response, service: Service
) -> InsurancePolicyRead:
    policy = await service.restore(policy_id)
    response.headers["ETag"] = etag_for(policy.version)
    return policy


# Where app/api/v1/router.py includes this module's routers (#799).
ROUTER_ORDER: Final[int] = 1100
