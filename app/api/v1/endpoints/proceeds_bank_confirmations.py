"""The bank's own view of an export shipping bill (#884, RLS-01) — thin.

A person records "bank shows open" / "bank shows closed" with the date they checked and a note.
One current confirmation per bill: `PUT` creates it (201, no `If-Match`) or replaces it (200,
`If-Match` required). The countdown rows show it and flag `differs_from_records`."""

from __future__ import annotations

import uuid
from typing import Annotated, Final

from fastapi import APIRouter, Depends, Header, Response, status

from app.api.deps import require
from app.api.deps.proceeds_bank_confirmations import get_proceeds_bank_confirmation_service
from app.api.screens import screens
from app.core.http import etag_for
from app.core.permissions import Permission
from app.schemas.export_proceeds import (
    ProceedsBankConfirmationRead,
    ProceedsBankConfirmationWrite,
)
from app.services.proceeds_bank_confirmation_service import ProceedsBankConfirmationService

READ = [Depends(require(Permission.FINANCE_READ))]
WRITE = [Depends(require(Permission.FINANCE_WRITE))]
SCREENS = screens("RLS-01")

Service = Annotated[
    ProceedsBankConfirmationService, Depends(get_proceeds_bank_confirmation_service)
]

router = APIRouter(prefix="/export-proceeds", tags=["export-proceeds"])
ROUTER_ORDER: Final[int] = 1000


@router.put(
    "/{declaration_id}/bank-confirmation",
    response_model=ProceedsBankConfirmationRead,
    dependencies=WRITE,
    operation_id="put_proceeds_bank_confirmation",
    summary="Record the bank's view of a shipping bill (shows open or closed)",
    responses={status.HTTP_201_CREATED: {"model": ProceedsBankConfirmationRead}},
    openapi_extra=SCREENS,
)
async def put_proceeds_bank_confirmation(
    declaration_id: uuid.UUID,
    body: ProceedsBankConfirmationWrite,
    response: Response,
    service: Service,
    if_match: Annotated[str | None, Header()] = None,
) -> ProceedsBankConfirmationRead:
    result = await service.put(declaration_id, body, if_match=if_match)
    if result.created:
        response.status_code = status.HTTP_201_CREATED
    response.headers["ETag"] = etag_for(result.confirmation.version)
    return result.confirmation


@router.get(
    "/{declaration_id}/bank-confirmation",
    response_model=ProceedsBankConfirmationRead,
    dependencies=READ,
    operation_id="get_proceeds_bank_confirmation",
    summary="The bank's view of a shipping bill, as last recorded",
    openapi_extra=SCREENS,
)
async def get_proceeds_bank_confirmation(
    declaration_id: uuid.UUID, response: Response, service: Service
) -> ProceedsBankConfirmationRead:
    confirmation = await service.get(declaration_id)
    response.headers["ETag"] = etag_for(confirmation.version)
    return confirmation
