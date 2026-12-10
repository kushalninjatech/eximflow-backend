"""Party bank accounts with second-person verification, and the party summary (PTY-03a/03d/06/07;
ADR 0078/0079)."""

from __future__ import annotations

import uuid
from typing import Annotated, Final

from fastapi import APIRouter, Depends, Header, Request, Response, status

from app.api.deps import (
    get_bank_account_service,
    get_idempotency_service,
    get_party_summary_service,
    require,
)
from app.api.screens import screens
from app.core.http import etag_for, parse_if_match
from app.core.permissions import Permission
from app.schemas.auth import CurrentUser
from app.schemas.company import (
    BankVerify,
    PartyBankAccountCreate,
    PartyBankAccountRead,
    PartyBankAccountUpdate,
)
from app.schemas.party import PartySummary
from app.services.bank_account_service import BankAccountService
from app.services.idempotency_service import IdempotencyService
from app.services.party_summary_service import PartySummaryService

router = APIRouter(prefix="/parties", tags=["parties"])

READ = [Depends(require(Permission.MASTER_READ))]
WRITE = [Depends(require(Permission.BANK_WRITE))]
verifier = require(Permission.BANK_VERIFY)
BANK_SCREENS = screens("PTY-03d", "PTY-06")


@router.get(
    "/{party_id}/summary",
    openapi_extra=screens("PTY-03a", "PTY-03g", "PTY-03h"),
    response_model=PartySummary,
    dependencies=READ,
    summary="Get a party's summary",
)
async def get_party_summary(
    party_id: uuid.UUID, service: PartySummaryService = Depends(get_party_summary_service)
) -> PartySummary:
    """Open quotations and orders, shipments in transit, receivables (finance only) and the last
    message exchanged."""
    return await service.summary(party_id)


@router.get(
    "/{party_id}/bank-accounts",
    openapi_extra=BANK_SCREENS,
    response_model=list[PartyBankAccountRead],
    dependencies=READ,
    summary="List a party's bank accounts",
)
async def list_party_bank_accounts(
    party_id: uuid.UUID, service: BankAccountService = Depends(get_bank_account_service)
) -> list[PartyBankAccountRead]:
    """Numbers are masked unless you are an owner or in finance."""
    return await service.list_party(party_id)


@router.post(
    "/{party_id}/bank-accounts",
    openapi_extra=BANK_SCREENS,
    response_model=PartyBankAccountRead,
    status_code=status.HTTP_201_CREATED,
    dependencies=WRITE,
    summary="Add a party bank account",
)
async def create_party_bank_account(
    party_id: uuid.UUID,
    body: PartyBankAccountCreate,
    request: Request,
    response: Response,
    idempotency_key: Annotated[str | None, Header()] = None,
    service: BankAccountService = Depends(get_bank_account_service),
    idempotency: IdempotencyService = Depends(get_idempotency_service),
) -> PartyBankAccountRead:
    """Starts unverified: a second person must verify it before payments can go to it."""
    account = await idempotency.run(
        idempotency_key,
        method="POST",
        path=request.url.path,
        body=body,
        status=status.HTTP_201_CREATED,
        call=lambda: service.create_party_account(party_id, body),
        model=PartyBankAccountRead,
        # Bank details never rest in the idempotency store (ADR 0079).
        reload=lambda bank_account_id: service.get_party_account(party_id, bank_account_id),
    )
    response.headers["ETag"] = etag_for(account.version)
    return account


@router.get(
    "/{party_id}/bank-accounts/{bank_account_id}",
    openapi_extra=BANK_SCREENS,
    response_model=PartyBankAccountRead,
    dependencies=READ,
    summary="Get a party bank account",
)
async def get_party_bank_account(
    party_id: uuid.UUID,
    bank_account_id: uuid.UUID,
    response: Response,
    service: BankAccountService = Depends(get_bank_account_service),
) -> PartyBankAccountRead:
    account = await service.get_party_account(party_id, bank_account_id)
    response.headers["ETag"] = etag_for(account.version)
    return account


@router.patch(
    "/{party_id}/bank-accounts/{bank_account_id}",
    openapi_extra=BANK_SCREENS,
    response_model=PartyBankAccountRead,
    dependencies=WRITE,
    summary="Change a party bank account",
)
async def update_party_bank_account(
    party_id: uuid.UUID,
    bank_account_id: uuid.UUID,
    body: PartyBankAccountUpdate,
    response: Response,
    if_match: Annotated[str | None, Header()] = None,
    service: BankAccountService = Depends(get_bank_account_service),
) -> PartyBankAccountRead:
    """Any change to the details resets verification."""
    account = await service.update_party_account(
        party_id, bank_account_id, body, expected_version=parse_if_match(if_match)
    )
    response.headers["ETag"] = etag_for(account.version)
    return account


@router.delete(
    "/{party_id}/bank-accounts/{bank_account_id}",
    openapi_extra=BANK_SCREENS,
    status_code=status.HTTP_204_NO_CONTENT,
    dependencies=WRITE,
    summary="Archive a party bank account",
)
async def archive_party_bank_account(
    party_id: uuid.UUID,
    bank_account_id: uuid.UUID,
    if_match: Annotated[str | None, Header()] = None,
    service: BankAccountService = Depends(get_bank_account_service),
) -> None:
    await service.archive_party_account(
        party_id, bank_account_id, expected_version=parse_if_match(if_match)
    )


@router.post(
    "/{party_id}/bank-accounts/{bank_account_id}/verify",
    openapi_extra=screens("PTY-07"),
    response_model=PartyBankAccountRead,
    summary="Verify a party bank account",
)
async def verify_party_bank_account(
    party_id: uuid.UUID,
    bank_account_id: uuid.UUID,
    body: BankVerify,
    response: Response,
    current: CurrentUser = Depends(verifier),
    service: BankAccountService = Depends(get_bank_account_service),
) -> PartyBankAccountRead:
    """By someone other than whoever entered or last changed the details, after confirming them
    through a channel from master data (a call back, not the message that brought them)."""
    account = await service.verify_party_account(current, party_id, bank_account_id, body)
    response.headers["ETag"] = etag_for(account.version)
    return account


# Where app/api/v1/router.py includes this module's routers (#799).
ROUTER_ORDER: Final[int] = 160
