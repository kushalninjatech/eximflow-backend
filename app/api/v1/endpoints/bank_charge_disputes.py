"""The bank's answer to a bank-charge dispute on a receipt (RCP-01, #876) — thin. Finance records
whether the bank refunded the excess charges (an amount) or declined; money at risk resolves the
receipt's bank overcharge `recovered` or `lost`. Reading needs `finance:read`, writing
`finance:write`. One live answer per receipt; archive it (`If-Match`) to record another."""

from __future__ import annotations

import uuid
from typing import Annotated

from fastapi import APIRouter, Depends, Header, status

from app.api.deps import require
from app.api.deps.bank_charge_disputes import get_bank_charge_dispute_service
from app.api.screens import screens
from app.core.http import parse_if_match
from app.core.permissions import Permission
from app.schemas.bank_charge_dispute import BankChargeDisputeCreate, BankChargeDisputeRead
from app.services.bank_charge_dispute_service import BankChargeDisputeService

router = APIRouter(prefix="/payments/{payment_id}/charge-disputes", tags=["payments"])

SCREENS = screens("RCP-01")


@router.get(
    "",
    response_model=list[BankChargeDisputeRead],
    dependencies=[Depends(require(Permission.FINANCE_READ))],
    summary="List the bank's answers to a bank-charge dispute on a receipt",
    openapi_extra=SCREENS,
)
async def list_charge_disputes(
    payment_id: uuid.UUID,
    include_archived: bool = False,
    service: BankChargeDisputeService = Depends(get_bank_charge_dispute_service),
) -> list[BankChargeDisputeRead]:
    """Newest first; at most one is live."""
    return await service.list(payment_id, include_archived=include_archived)


@router.post(
    "",
    response_model=BankChargeDisputeRead,
    status_code=status.HTTP_201_CREATED,
    dependencies=[Depends(require(Permission.FINANCE_WRITE))],
    summary="Record the bank's answer to a bank-charge dispute",
    openapi_extra=SCREENS,
)
async def create_charge_dispute(
    payment_id: uuid.UUID,
    body: BankChargeDisputeCreate,
    service: BankChargeDisputeService = Depends(get_bank_charge_dispute_service),
) -> BankChargeDisputeRead:
    """409 `no_bank_charges` (the receipt has none), `refund_above_charges` (the refund is more
    than the receipt's bank charges), `dispute_exists` (a live answer is recorded)."""
    return await service.create(payment_id, body)


@router.delete(
    "/{dispute_id}",
    status_code=status.HTTP_204_NO_CONTENT,
    dependencies=[Depends(require(Permission.FINANCE_WRITE))],
    summary="Archive the bank's answer to a bank-charge dispute",
    openapi_extra=SCREENS,
)
async def archive_charge_dispute(
    payment_id: uuid.UUID,
    dispute_id: uuid.UUID,
    if_match: Annotated[str | None, Header()] = None,
    service: BankChargeDisputeService = Depends(get_bank_charge_dispute_service),
) -> None:
    await service.archive(payment_id, dispute_id, expected_version=parse_if_match(if_match))
