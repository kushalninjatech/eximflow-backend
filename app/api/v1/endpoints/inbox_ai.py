"""Smart inbox and Orders "AI analysis" endpoints — thin (BUILD_PROMPT §1.4; ADR 0049-0051).

- `GET  /inbox/threads/{id}/analysis`: the Inbox card(s) of a conversation.
- `POST /inbox/threads/{id}/draft-reply`: draft a reply from an instruction; it lands in Approvals.
- `POST /inbox/messages/{id}/suggest-payment`: read a bank advice into a suggested payment (never
  recorded or applied; the person posts it to `/payments`, ADR 0063).

Every POST here needs its AI feature (ADR 0080): 409 `ai_feature_disabled` while it is off.
- `POST /orders/requirements/{id}/analyse`: (re)run the AI analysis of a requirement.
- `GET  /orders/requirements/{id}/analysis`: the latest analysis.
"""

from __future__ import annotations

import uuid
from typing import Final

from fastapi import APIRouter, Depends

from app.api.deps import (
    get_inbox_ai_service,
    get_payment_advice_service,
    get_requirement_analysis_service,
    get_tenant_context,
    require,
    require_ai,
)
from app.api.screens import screens
from app.core.ai_features import AIFeature
from app.core.permissions import Permission
from app.core.tenancy import TenantContext
from app.schemas.approval import ProposalOutcome
from app.schemas.intake import ReplyDraftRequest, RequirementAnalysisRead, ThreadAnalysis
from app.schemas.payment_advice import PaymentAdviceSuggestion
from app.services.inbox_ai_service import InboxAIService
from app.services.payment_advice_service import PaymentAdviceService
from app.services.requirement_analysis_service import RequirementAnalysisService

inbox_router = APIRouter(prefix="/inbox", tags=["inbox"])
orders_router = APIRouter(prefix="/orders", tags=["orders"])

READ = [Depends(require(Permission.TRADE_READ))]
WRITE = [Depends(require(Permission.TRADE_WRITE))]
INBOX_AI = [*WRITE, Depends(require_ai(AIFeature.SMART_INBOX))]


@inbox_router.get(
    "/threads/{thread_id}/analysis",
    response_model=ThreadAnalysis,
    dependencies=READ,
    openapi_extra=screens("INB-06"),
)
async def thread_analysis(
    thread_id: uuid.UUID, service: InboxAIService = Depends(get_inbox_ai_service)
) -> ThreadAnalysis:
    return await service.analysis(thread_id)


@inbox_router.post(
    "/threads/{thread_id}/draft-reply",
    response_model=ProposalOutcome,
    status_code=201,
    dependencies=INBOX_AI,
    openapi_extra=screens("INB-06"),
)
async def draft_reply(
    thread_id: uuid.UUID,
    body: ReplyDraftRequest,
    service: InboxAIService = Depends(get_inbox_ai_service),
) -> ProposalOutcome:
    return await service.reply_draft(thread_id, body.instruction)


@inbox_router.post(
    "/messages/{message_id}/suggest-payment",
    response_model=PaymentAdviceSuggestion,
    dependencies=[
        Depends(require(Permission.FINANCE_READ)),
        Depends(require_ai(AIFeature.COLLECTIONS)),
    ],
    openapi_extra=screens("RCP-02"),
)
async def suggest_payment(
    message_id: uuid.UUID,
    service: PaymentAdviceService = Depends(get_payment_advice_service),
) -> PaymentAdviceSuggestion:
    """Suggested by AI: the `POST /payments` body (source `advice_email`) and candidate invoices
    from a payment advice email. Nothing is recorded or applied."""
    return await service.suggest(message_id)


@orders_router.post(
    "/requirements/{requirement_id}/analyse",
    response_model=RequirementAnalysisRead,
    dependencies=INBOX_AI,
    openapi_extra=screens("ENQ-06"),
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
    openapi_extra=screens("ENQ-06"),
)
async def requirement_analysis(
    requirement_id: uuid.UUID,
    ctx: TenantContext = Depends(get_tenant_context),
    service: RequirementAnalysisService = Depends(get_requirement_analysis_service),
) -> RequirementAnalysisRead:
    return await service.get(ctx, requirement_id)


# Where app/api/v1/router.py includes this module's routers (#799).
EXTRA_ROUTERS: Final[tuple[tuple[int, APIRouter], ...]] = (
    (620, inbox_router),
    (630, orders_router),
)
