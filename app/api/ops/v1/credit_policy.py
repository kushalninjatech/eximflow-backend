"""The AI credit policy for platform operators (#741, ADR 0760): the platform defaults, one
workspace's override (null = inherit) with its effective policy, and adding a platform-wide
rate-card row (now or later, never in the past). Behind the router-level operator guard; writes
need role `operator`."""

from __future__ import annotations

import uuid
from typing import Annotated

from fastapi import APIRouter, Depends, Header, Response, status

from app.api.deps import get_session_factory
from app.api.ops.deps import get_operator
from app.core.http import etag_for, parse_if_match
from app.db.session import SessionMaker
from app.schemas.ai_credit_policy_ops import (
    OpsCreditPolicyDefaultsRead,
    OpsCreditPolicyDefaultsUpdate,
    OpsCreditPolicyOverrideUpdate,
    OpsCreditRateCreate,
    OpsCreditRateRead,
    OpsWorkspaceCreditPolicyRead,
)
from app.schemas.platform_ops import Operator
from app.services.ai_credit_policy_service import CreditPolicyOpsService

router = APIRouter()


def get_credit_policy_ops_service(
    operator: Operator = Depends(get_operator),
    sessions: SessionMaker = Depends(get_session_factory),
) -> CreditPolicyOpsService:
    return CreditPolicyOpsService(sessions, operator)


Service = Annotated[CreditPolicyOpsService, Depends(get_credit_policy_ops_service)]


@router.get(
    "/credits/policy",
    response_model=OpsCreditPolicyDefaultsRead,
    summary="Read the platform AI credit policy defaults",
)
async def get_credit_policy_defaults(service: Service) -> OpsCreditPolicyDefaultsRead:
    """Monthly grant, roll-over, at-zero mode, runaway multiple and low line every workspace
    inherits; `is_default` is true while the code defaults apply."""
    return await service.get_defaults()


@router.put(
    "/credits/policy",
    response_model=OpsCreditPolicyDefaultsRead,
    summary="Change the platform AI credit policy defaults",
)
async def put_credit_policy_defaults(
    body: OpsCreditPolicyDefaultsUpdate, service: Service
) -> OpsCreditPolicyDefaultsRead:
    """All five fields. Grant and roll-over apply from each workspace's next monthly cycle (a
    raised grant tops up the current month); the rest on the next read."""
    return await service.set_defaults(body)


@router.get(
    "/workspaces/{tenant_id}/credits/policy",
    response_model=OpsWorkspaceCreditPolicyRead,
    summary="Read a workspace's AI credit policy override and effective policy",
)
async def get_workspace_credit_policy(
    tenant_id: uuid.UUID, response: Response, service: Service
) -> OpsWorkspaceCreditPolicyRead:
    """`ETag` is the override's version (`W/"0"` without one)."""
    read = await service.get_workspace(tenant_id)
    response.headers["ETag"] = etag_for(read.version)
    return read


@router.put(
    "/workspaces/{tenant_id}/credits/policy",
    response_model=OpsWorkspaceCreditPolicyRead,
    summary="Set a workspace's AI credit policy override",
)
async def put_workspace_credit_policy(
    tenant_id: uuid.UUID,
    body: OpsCreditPolicyOverrideUpdate,
    response: Response,
    service: Service,
    if_match: Annotated[str | None, Header()] = None,
) -> OpsWorkspaceCreditPolicyRead:
    """A full replace: every field present, null inherits the platform default. `If-Match` is
    required (`W/"0"` creates the override)."""
    read = await service.set_workspace(tenant_id, body, parse_if_match(if_match))
    response.headers["ETag"] = etag_for(read.version)
    return read


@router.delete(
    "/workspaces/{tenant_id}/credits/policy",
    response_model=OpsWorkspaceCreditPolicyRead,
    summary="Remove a workspace's AI credit policy override",
)
async def delete_workspace_credit_policy(
    tenant_id: uuid.UUID,
    response: Response,
    service: Service,
    if_match: Annotated[str | None, Header()] = None,
) -> OpsWorkspaceCreditPolicyRead:
    """The workspace goes back to the platform defaults; returns the now inherited policy."""
    read = await service.clear_workspace(tenant_id, parse_if_match(if_match))
    response.headers["ETag"] = etag_for(read.version)
    return read


@router.post(
    "/credits/rates",
    response_model=OpsCreditRateRead,
    status_code=status.HTTP_201_CREATED,
    summary="Add a platform-wide AI credit rate",
)
async def add_credit_rate(body: OpsCreditRateCreate, service: Service) -> OpsCreditRateRead:
    """Effective now (no `effective_from`) or later, never in the past: usage before it is
    still charged at the old rate. Existing rows are never edited."""
    return await service.add_rate(body)
