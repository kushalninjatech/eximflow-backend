"""Refund account status on company bank accounts (SET-04, #880).

A person records whether an account is registered with the authority for refunds and what its
payment system said (IN: ICEGATE / PFMS); a not-validated account blocks the entity's open refund
claims under the pack's programmes. Writes take `If-Match` and answer with an `ETag`.
"""

from __future__ import annotations

import uuid
from typing import Annotated, Final

from fastapi import APIRouter, Depends, Header, Response

from app.api.deps import require
from app.api.deps.refund_accounts import get_refund_account_service
from app.api.screens import screens
from app.core.http import etag_for, parse_if_match
from app.core.permissions import Permission
from app.schemas.company import CompanyBankAccountRead
from app.schemas.refund_accounts import PayoutAccountRuleRead, RefundAccountStatusUpdate
from app.services.refund_account_service import RefundAccountService

router = APIRouter()
ROUTER_ORDER: Final[int] = 1000

SCREENS = screens("SET-04")


@router.put(
    "/bank-accounts/{bank_account_id}/refund-status",
    openapi_extra=SCREENS,
    response_model=CompanyBankAccountRead,
    dependencies=[Depends(require(Permission.FINANCE_WRITE))],
    tags=["bank-accounts"],
    summary="Set a company bank account's refund status",
    operation_id="set_bank_account_refund_status",
)
async def set_bank_account_refund_status(
    bank_account_id: uuid.UUID,
    body: RefundAccountStatusUpdate,
    response: Response,
    if_match: Annotated[str | None, Header()] = None,
    service: RefundAccountService = Depends(get_refund_account_service),
) -> CompanyBankAccountRead:
    """Records what you saw on the authority's portal (India: whether PFMS validated the account
    registered on ICEGATE for IGST refunds). `not_validated` blocks the entity's open refund
    claims while no account is `validated`; `none` and `registered` never block."""
    account = await service.set_status(
        bank_account_id, body, expected_version=parse_if_match(if_match)
    )
    response.headers["ETag"] = etag_for(account.version)
    return account


@router.get(
    "/refund-account-rules",
    openapi_extra=SCREENS,
    response_model=list[PayoutAccountRuleRead],
    dependencies=[Depends(require(Permission.TENANT_READ))],
    tags=["bank-accounts"],
    summary="List the refund account rules of an entity's country",
    operation_id="list_refund_account_rules",
)
async def list_refund_account_rules(
    entity_id: uuid.UUID | None = None,
    service: RefundAccountService = Depends(get_refund_account_service),
) -> list[PayoutAccountRuleRead]:
    """Empty when the entity's country pack pays no refund into a registered account."""
    return await service.rules(entity_id)
