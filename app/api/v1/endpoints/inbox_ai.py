"""Smart inbox and Orders "AI analysis" endpoints — thin (BUILD_PROMPT §1.4; ADR 0049-0051).

- `GET  /inbox/threads/{id}/analysis`: the Inbox card(s) of a conversation.
- `POST /inbox/threads/{id}/reply-draft`: draft a reply from an instruction; it lands in Approvals.
- `POST /orders/requirements/{id}/analyse`: (re)run the AI analysis of a requirement.
- `GET  /orders/requirements/{id}/analysis`: the latest analysis.
"""

from __future__ import annotations

import uuid

from fastapi import APIRouter, Depends

from app.api.deps import (
    get_inbox_ai_service,
    get_requirement_analysis_service,
    get_tenant_context,
    require,
)
from app.core.permissions import Permission
from app.core.tenancy import TenantContext
from app.schemas.approval import ProposalOutcome
from app.schemas.intake import ReplyDraftRequest, RequirementAnalysisRead, ThreadAnalysis
from app.services.inbox_ai_service import InboxAIService
from app.services.requirement_analysis_service import RequirementAnalysisService

inbox_router = APIRouter(prefix="/inbox", tags=["inbox"])
orders_router = APIRouter(prefix="/orders", tags=["orders"])

READ = [Depends(require(Permission.TRADE_READ))]
WRITE = [Depends(require(Permission.TRADE_WRITE))]


@inbox_router.get("/threads/{thread_id}/analysis", response_model=ThreadAnalysis, dependencies=READ)
async def thread_analysis(
    thread_id: uuid.UUID, service: InboxAIService = Depends(get_inbox_ai_service)
) -> ThreadAnalysis:
    return await service.analysis(thread_id)


@inbox_router.post(
    "/threads/{thread_id}/reply-draft",
    response_model=ProposalOutcome,
    status_code=201,
    dependencies=WRITE,
)
async def reply_draft(
    thread_id: uuid.UUID,
    body: ReplyDraftRequest,
    service: InboxAIService = Depends(get_inbox_ai_service),
) -> ProposalOutcome:
    return await service.reply_draft(thread_id, body.instruction)


@orders_router.post(
    "/requirements/{requirement_id}/analyse",
    response_model=RequirementAnalysisRead,
    dependencies=WRITE,
)
async def analyse_requirement(
    requirement_id: uuid.UUID,
    ctx: TenantContext = Depends(get_tenant_context),
    service: RequirementAnalysisService = Depends(get_requirement_analysis_service),
) -> RequirementAnalysisRead:
    return await service.analyse(ctx, requirement_id)


@orders_router.get(
    "/requirements/{requirement_id}/analysis",
    response_model=RequirementAnalysisRead,
    dependencies=READ,
)
async def requirement_analysis(
    requirement_id: uuid.UUID,
    ctx: TenantContext = Depends(get_tenant_context),
    service: RequirementAnalysisService = Depends(get_requirement_analysis_service),
) -> RequirementAnalysisRead:
    return await service.get(ctx, requirement_id)
