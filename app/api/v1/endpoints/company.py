"""Company setup: brand images, registrations, company bank accounts and payment terms
(SET-02/03/04/10, ONB-01/02; ADR 0078/0079).

Versioned records answer with an `ETag`; writes take `If-Match`; creates accept an
`Idempotency-Key`.
"""

from __future__ import annotations

import uuid
from typing import Annotated, Final

from fastapi import APIRouter, Depends, File, Header, Query, Request, Response, UploadFile, status

from app.api.deps import (
    get_bank_account_service,
    get_company_service,
    get_idempotency_service,
    get_payment_term_service,
    require,
    require_any,
)
from app.api.screens import screens
from app.api.uploads import read_capped
from app.core.config import get_settings
from app.core.http import etag_for, parse_if_match
from app.core.permissions import Permission
from app.schemas.common import CountryCode, CurrencyCode
from app.schemas.company import (
    BrandImageRead,
    BrandRead,
    CompanyBankAccountCreate,
    CompanyBankAccountRead,
    CompanyBankAccountUpdate,
    PaymentTermCreate,
    PaymentTermRead,
    PaymentTermUpdate,
    RegistrationCreate,
    RegistrationRead,
    RegistrationTypes,
    RegistrationUpdate,
)
from app.schemas.pagination import Page
from app.services.bank_account_service import BankAccountService
from app.services.company_service import CompanyService
from app.services.idempotency_service import IdempotencyService
from app.services.payment_term_service import PaymentTermService

router = APIRouter()

TENANT_READ = [Depends(require(Permission.TENANT_READ))]
SETTINGS = [Depends(require(Permission.SETTINGS_MANAGE))]
# The company's own bank accounts: owners and finance.
BANK_SETTINGS = [Depends(require(Permission.FINANCE_WRITE))]
TERMS_READ = [Depends(require(Permission.MASTER_READ))]
TERMS_WRITE = [Depends(require_any(Permission.SETTINGS_MANAGE, Permission.FINANCE_WRITE))]
Limit = Annotated[int | None, Query(ge=1, le=200)]
# Screen ids (ADR 0081 §3), as in docs/product/API_PLAN.md.
BRAND_SCREENS = screens("SET-02", "TPL-02")
REGISTRATION_SCREENS = screens("ONB-01", "SET-03")
BANK_SCREENS = screens("ONB-02", "SET-04")
TERM_SCREENS = screens("QUO-02", "SET-10", "SO-02a")

# ---------------------------------------------------------------- brand


@router.get(
    "/workspace/brand",
    openapi_extra=BRAND_SCREENS,
    response_model=BrandRead,
    dependencies=TENANT_READ,
    tags=["workspace"],
    summary="Get the logo and letterhead",
)
async def get_brand(service: CompanyService = Depends(get_company_service)) -> BrandRead:
    return await service.brand()


@router.put(
    "/workspace/logo",
    openapi_extra=BRAND_SCREENS,
    response_model=BrandImageRead,
    dependencies=SETTINGS,
    tags=["workspace"],
    summary="Upload the company logo",
)
async def put_logo(
    file: Annotated[UploadFile, File(description="PNG or JPEG, up to 512 KB")],
    service: CompanyService = Depends(get_company_service),
) -> BrandImageRead:
    """Printed on generated documents when their template has no logo of its own."""
    return await service.put_logo(await read_capped(file, get_settings().brand_logo_max_bytes))


@router.put(
    "/workspace/letterhead",
    openapi_extra=BRAND_SCREENS,
    response_model=BrandImageRead,
    dependencies=SETTINGS,
    tags=["workspace"],
    summary="Upload the letterhead",
)
async def put_letterhead(
    file: Annotated[UploadFile, File(description="PNG or JPEG, up to 2 MB")],
    service: CompanyService = Depends(get_company_service),
) -> BrandImageRead:
    """A full-width header image printed at the top of generated documents."""
    data = await read_capped(file, get_settings().brand_letterhead_max_bytes)
    return await service.put_letterhead(data)


# ---------------------------------------------------------------- registrations


@router.get(
    "/registration-types",
    openapi_extra=REGISTRATION_SCREENS,
    response_model=RegistrationTypes,
    dependencies=TENANT_READ,
    tags=["registrations"],
    summary="List registration types",
)
async def list_registration_types(
    country: CountryCode | None = None, service: CompanyService = Depends(get_company_service)
) -> RegistrationTypes:
    """What the country pack knows (default: the workspace's country)."""
    return await service.registration_types(country)


@router.get(
    "/registrations",
    openapi_extra=REGISTRATION_SCREENS,
    response_model=Page[RegistrationRead],
    dependencies=TENANT_READ,
    tags=["registrations"],
    summary="List registrations",
)
async def list_registrations(
    type_code: Annotated[str | None, Query(max_length=32)] = None,
    country: CountryCode | None = None,
    expiring_within_days: Annotated[int | None, Query(ge=0, le=3650)] = None,
    include_archived: bool = False,
    entity_id: uuid.UUID | None = None,
    location_id: uuid.UUID | None = None,
    cursor: str | None = None,
    limit: Limit = None,
    service: CompanyService = Depends(get_company_service),
) -> Page[RegistrationRead]:
    """A page of registrations; `entity_id` / `location_id` narrow it to one legal entity or
    one branch, plant or warehouse (ADR 0130)."""
    return await service.list_registrations(
        type_code=type_code,
        country=country,
        expiring_within_days=expiring_within_days,
        include_archived=include_archived,
        cursor=cursor,
        limit=limit,
        entity_id=entity_id,
        location_id=location_id,
    )


@router.post(
    "/registrations",
    openapi_extra=REGISTRATION_SCREENS,
    response_model=RegistrationRead,
    status_code=status.HTTP_201_CREATED,
    dependencies=SETTINGS,
    tags=["registrations"],
    summary="Add a registration",
)
async def create_registration(
    body: RegistrationCreate,
    request: Request,
    response: Response,
    idempotency_key: Annotated[str | None, Header()] = None,
    service: CompanyService = Depends(get_company_service),
    idempotency: IdempotencyService = Depends(get_idempotency_service),
) -> RegistrationRead:
    """The number is checked by the issuing country's pack; expiring types need an expiry date
    and get renewal reminders."""
    reg = await idempotency.run(
        idempotency_key,
        method="POST",
        path=request.url.path,
        body=body,
        status=status.HTTP_201_CREATED,
        call=lambda: service.create_registration(body),
        model=RegistrationRead,
    )
    response.headers["ETag"] = etag_for(reg.version)
    return reg


@router.get(
    "/registrations/{registration_id}",
    openapi_extra=REGISTRATION_SCREENS,
    response_model=RegistrationRead,
    dependencies=TENANT_READ,
    tags=["registrations"],
    summary="Get a registration",
)
async def get_registration(
    registration_id: uuid.UUID,
    response: Response,
    service: CompanyService = Depends(get_company_service),
) -> RegistrationRead:
    reg = await service.get_registration(registration_id)
    response.headers["ETag"] = etag_for(reg.version)
    return reg


@router.patch(
    "/registrations/{registration_id}",
    openapi_extra=REGISTRATION_SCREENS,
    response_model=RegistrationRead,
    dependencies=SETTINGS,
    tags=["registrations"],
    summary="Update a registration",
)
async def update_registration(
    registration_id: uuid.UUID,
    body: RegistrationUpdate,
    response: Response,
    if_match: Annotated[str | None, Header()] = None,
    service: CompanyService = Depends(get_company_service),
) -> RegistrationRead:
    reg = await service.update_registration(
        registration_id, body, expected_version=parse_if_match(if_match)
    )
    response.headers["ETag"] = etag_for(reg.version)
    return reg


@router.delete(
    "/registrations/{registration_id}",
    openapi_extra=REGISTRATION_SCREENS,
    status_code=status.HTTP_204_NO_CONTENT,
    dependencies=SETTINGS,
    tags=["registrations"],
    summary="Archive a registration",
)
async def archive_registration(
    registration_id: uuid.UUID,
    if_match: Annotated[str | None, Header()] = None,
    service: CompanyService = Depends(get_company_service),
) -> None:
    await service.archive_registration(registration_id, expected_version=parse_if_match(if_match))


# ---------------------------------------------------------------- company bank accounts


@router.get(
    "/bank-accounts",
    openapi_extra=BANK_SCREENS,
    response_model=Page[CompanyBankAccountRead],
    dependencies=TENANT_READ,
    tags=["bank-accounts"],
    summary="List company bank accounts",
)
async def list_bank_accounts(
    currency: CurrencyCode | None = None,
    include_archived: bool = False,
    cursor: str | None = None,
    limit: Limit = None,
    entity_id: uuid.UUID | None = None,
    service: BankAccountService = Depends(get_bank_account_service),
) -> Page[CompanyBankAccountRead]:
    """Numbers are masked unless you are an owner or in finance. `entity_id` narrows the list to
    one legal entity's accounts (ADR 0130)."""
    return await service.list_company(
        currency=currency,
        include_archived=include_archived,
        cursor=cursor,
        limit=limit,
        entity_id=entity_id,
    )


@router.post(
    "/bank-accounts",
    openapi_extra=BANK_SCREENS,
    response_model=CompanyBankAccountRead,
    status_code=status.HTTP_201_CREATED,
    dependencies=BANK_SETTINGS,
    tags=["bank-accounts"],
    summary="Add a company bank account",
)
async def create_bank_account(
    body: CompanyBankAccountCreate,
    request: Request,
    response: Response,
    idempotency_key: Annotated[str | None, Header()] = None,
    service: BankAccountService = Depends(get_bank_account_service),
    idempotency: IdempotencyService = Depends(get_idempotency_service),
) -> CompanyBankAccountRead:
    """The first account of a currency becomes its default (printed on PIs and invoices)."""
    account = await idempotency.run(
        idempotency_key,
        method="POST",
        path=request.url.path,
        body=body,
        status=status.HTTP_201_CREATED,
        call=lambda: service.create_company(body),
        model=CompanyBankAccountRead,
        # Bank details never rest in the idempotency store (ADR 0079).
        reload=service.get_company,
    )
    response.headers["ETag"] = etag_for(account.version)
    return account


@router.get(
    "/bank-accounts/{bank_account_id}",
    openapi_extra=BANK_SCREENS,
    response_model=CompanyBankAccountRead,
    dependencies=TENANT_READ,
    tags=["bank-accounts"],
    summary="Get a company bank account",
)
async def get_bank_account(
    bank_account_id: uuid.UUID,
    response: Response,
    service: BankAccountService = Depends(get_bank_account_service),
) -> CompanyBankAccountRead:
    account = await service.get_company(bank_account_id)
    response.headers["ETag"] = etag_for(account.version)
    return account


@router.patch(
    "/bank-accounts/{bank_account_id}",
    openapi_extra=BANK_SCREENS,
    response_model=CompanyBankAccountRead,
    dependencies=BANK_SETTINGS,
    tags=["bank-accounts"],
    summary="Update a company bank account",
)
async def update_bank_account(
    bank_account_id: uuid.UUID,
    body: CompanyBankAccountUpdate,
    response: Response,
    if_match: Annotated[str | None, Header()] = None,
    service: BankAccountService = Depends(get_bank_account_service),
) -> CompanyBankAccountRead:
    account = await service.update_company(
        bank_account_id, body, expected_version=parse_if_match(if_match)
    )
    response.headers["ETag"] = etag_for(account.version)
    return account


@router.delete(
    "/bank-accounts/{bank_account_id}",
    openapi_extra=BANK_SCREENS,
    status_code=status.HTTP_204_NO_CONTENT,
    dependencies=BANK_SETTINGS,
    tags=["bank-accounts"],
    summary="Archive a company bank account",
)
async def archive_bank_account(
    bank_account_id: uuid.UUID,
    if_match: Annotated[str | None, Header()] = None,
    service: BankAccountService = Depends(get_bank_account_service),
) -> None:
    await service.archive_company(bank_account_id, expected_version=parse_if_match(if_match))


# ---------------------------------------------------------------- payment terms


@router.get(
    "/payment-terms",
    openapi_extra=TERM_SCREENS,
    response_model=Page[PaymentTermRead],
    dependencies=TERMS_READ,
    tags=["payment-terms"],
    summary="List payment terms",
)
async def list_payment_terms(
    q: Annotated[str | None, Query(max_length=100)] = None,
    include_archived: bool = False,
    cursor: str | None = None,
    limit: Limit = None,
    service: PaymentTermService = Depends(get_payment_term_service),
) -> Page[PaymentTermRead]:
    return await service.list(q=q, include_archived=include_archived, cursor=cursor, limit=limit)


@router.post(
    "/payment-terms",
    openapi_extra=TERM_SCREENS,
    response_model=PaymentTermRead,
    status_code=status.HTTP_201_CREATED,
    dependencies=TERMS_WRITE,
    tags=["payment-terms"],
    summary="Add a payment term",
)
async def create_payment_term(
    body: PaymentTermCreate,
    request: Request,
    response: Response,
    idempotency_key: Annotated[str | None, Header()] = None,
    service: PaymentTermService = Depends(get_payment_term_service),
    idempotency: IdempotencyService = Depends(get_idempotency_service),
) -> PaymentTermRead:
    term = await idempotency.run(
        idempotency_key,
        method="POST",
        path=request.url.path,
        body=body,
        status=status.HTTP_201_CREATED,
        call=lambda: service.create(body),
        model=PaymentTermRead,
    )
    response.headers["ETag"] = etag_for(term.version)
    return term


@router.get(
    "/payment-terms/{payment_term_id}",
    openapi_extra=TERM_SCREENS,
    response_model=PaymentTermRead,
    dependencies=TERMS_READ,
    tags=["payment-terms"],
    summary="Get a payment term",
)
async def get_payment_term(
    payment_term_id: uuid.UUID,
    response: Response,
    service: PaymentTermService = Depends(get_payment_term_service),
) -> PaymentTermRead:
    term = await service.get(payment_term_id)
    response.headers["ETag"] = etag_for(term.version)
    return term


@router.patch(
    "/payment-terms/{payment_term_id}",
    openapi_extra=TERM_SCREENS,
    response_model=PaymentTermRead,
    dependencies=TERMS_WRITE,
    tags=["payment-terms"],
    summary="Update a payment term",
)
async def update_payment_term(
    payment_term_id: uuid.UUID,
    body: PaymentTermUpdate,
    response: Response,
    if_match: Annotated[str | None, Header()] = None,
    service: PaymentTermService = Depends(get_payment_term_service),
) -> PaymentTermRead:
    """Quotations and orders keep the snapshot they took; this changes new ones only."""
    term = await service.update(payment_term_id, body, expected_version=parse_if_match(if_match))
    response.headers["ETag"] = etag_for(term.version)
    return term


@router.delete(
    "/payment-terms/{payment_term_id}",
    openapi_extra=TERM_SCREENS,
    status_code=status.HTTP_204_NO_CONTENT,
    dependencies=TERMS_WRITE,
    tags=["payment-terms"],
    summary="Archive a payment term",
)
async def archive_payment_term(
    payment_term_id: uuid.UUID,
    if_match: Annotated[str | None, Header()] = None,
    service: PaymentTermService = Depends(get_payment_term_service),
) -> None:
    """409 while parties use it as their default."""
    await service.archive(payment_term_id, expected_version=parse_if_match(if_match))


# Where app/api/v1/router.py includes this module's routers (#799).
ROUTER_ORDER: Final[int] = 80
