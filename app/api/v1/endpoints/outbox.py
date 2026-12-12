"""Outbox: undo an automatic action inside its undo window (BUILD_PROMPT §8.7)."""

from __future__ import annotations

import uuid
from typing import Final

from fastapi import APIRouter, Depends

from app.api.deps import get_approval_service, require
from app.api.screens import screens
from app.core.permissions import Permission
from app.schemas.approval import UndoResult
from app.schemas.auth import CurrentUser
from app.services.approval_service import ApprovalService

# The deciding member (role + approval limit) is needed by the service, not just checked.
DECIDE = require(Permission.APPROVALS_DECIDE)

router = APIRouter(prefix="/outbox", tags=["outbox"])


@router.post("/{outbox_item_id}/undo", response_model=UndoResult, openapi_extra=screens("MSG-01"))
async def undo(
    outbox_item_id: uuid.UUID,
    actor: CurrentUser = Depends(DECIDE),
    service: ApprovalService = Depends(get_approval_service),
) -> UndoResult:
    return await service.undo(outbox_item_id, actor)


# --- #30 autonomy demotion: "this was wrong" on an automatic item (ADR 0210 §5.3, ADR 0459)
from fastapi import Header, Request, status  # noqa: E402

from app.api.deps import get_idempotency_service  # noqa: E402
from app.schemas.outbox import ReportWrongCreate, ReportWrongRead  # noqa: E402
from app.services.idempotency_service import IdempotencyService  # noqa: E402


@router.post(
    "/{outbox_item_id}/report-wrong",
    response_model=ReportWrongRead,
    operation_id="report_outbox_item_wrong",
    summary="Report an item that ran on its own as wrong; a critical reason sets its policy "
    "back to always ask",
    openapi_extra=screens("AI-02", "AI-03"),
)
async def report_wrong(
    outbox_item_id: uuid.UUID,
    body: ReportWrongCreate,
    request: Request,
    actor: CurrentUser = Depends(DECIDE),
    service: ApprovalService = Depends(get_approval_service),
    idempotency: IdempotencyService = Depends(get_idempotency_service),
    idempotency_key: str | None = Header(default=None),
) -> ReportWrongRead:
    return await idempotency.run(
        idempotency_key,
        method="POST",
        path=request.url.path,
        body=body,
        status=status.HTTP_200_OK,
        call=lambda: service.report_wrong(outbox_item_id, body, actor),
        model=ReportWrongRead,
    )


# --- end #30


# Where app/api/v1/router.py includes this module's routers (#799).
ROUTER_ORDER: Final[int] = 530
