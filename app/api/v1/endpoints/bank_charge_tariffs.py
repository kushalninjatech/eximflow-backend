"""Bank charge tariffs (SET-04, #672) — thin. What the bank agreed to deduct from an inward
remittance on a company bank account; money at risk compares it with the charges on receipts.
Reading needs `finance:read`, writing `finance:write`. Tariffs are immutable: add a newer one, or
archive one (`If-Match`)."""

from __future__ import annotations

import uuid
from typing import Annotated

from fastapi import APIRouter, Depends, Header, status

from app.api.deps import require
from app.api.deps.bank_charge_tariffs import get_bank_charge_tariff_service
from app.api.screens import screens
from app.core.http import parse_if_match
from app.core.permissions import Permission
from app.schemas.bank_charge_tariff import BankChargeTariffCreate, BankChargeTariffRead
from app.services.bank_charge_tariff_service import BankChargeTariffService

router = APIRouter(prefix="/bank-accounts/{bank_account_id}/charge-tariffs", tags=["bank-accounts"])

SCREENS = screens("SET-04")


@router.get(
    "",
    response_model=list[BankChargeTariffRead],
    dependencies=[Depends(require(Permission.FINANCE_READ))],
    summary="List the bank charge tariffs of a company bank account",
    openapi_extra=SCREENS,
)
async def list_charge_tariffs(
    bank_account_id: uuid.UUID,
    include_archived: bool = False,
    service: BankChargeTariffService = Depends(get_bank_charge_tariff_service),
) -> list[BankChargeTariffRead]:
    """By currency, the newest first."""
    return await service.list(bank_account_id, include_archived=include_archived)


@router.post(
    "",
    response_model=BankChargeTariffRead,
    status_code=status.HTTP_201_CREATED,
    dependencies=[Depends(require(Permission.FINANCE_WRITE))],
    summary="Add a bank charge tariff",
    openapi_extra=SCREENS,
)
async def create_charge_tariff(
    bank_account_id: uuid.UUID,
    body: BankChargeTariffCreate,
    service: BankChargeTariffService = Depends(get_bank_charge_tariff_service),
) -> BankChargeTariffRead:
    """It must start after every live tariff of the account and currency (409
    `tariff_not_latest`); an archived account takes none (409 `bank_account_archived`)."""
    return await service.create(bank_account_id, body)


@router.delete(
    "/{tariff_id}",
    status_code=status.HTTP_204_NO_CONTENT,
    dependencies=[Depends(require(Permission.FINANCE_WRITE))],
    summary="Archive a bank charge tariff",
    openapi_extra=SCREENS,
)
async def archive_charge_tariff(
    bank_account_id: uuid.UUID,
    tariff_id: uuid.UUID,
    if_match: Annotated[str | None, Header()] = None,
    service: BankChargeTariffService = Depends(get_bank_charge_tariff_service),
) -> None:
    await service.archive(bank_account_id, tariff_id, expected_version=parse_if_match(if_match))
