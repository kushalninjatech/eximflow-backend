"""A product's specifications, certificates and SDS, and approved suppliers (PRD-03e/f/g, PRD-06;
ADRs 0133, 0134) — thin."""

from __future__ import annotations

import uuid
from datetime import date
from typing import Annotated, Final

from fastapi import APIRouter, Depends, Header, Query, Request, Response, status

from app.api.deps import (
    get_idempotency_service,
    get_product_certificate_service,
    get_product_spec_service,
    get_product_supplier_service,
    require,
)
from app.api.screens import screens
from app.core.http import etag_for, parse_if_match
from app.core.permissions import Permission
from app.core.quality_constants import CertificateType, SpecStatus, SupplierApproval
from app.schemas.quality import (
    CertificateCreate,
    CertificatePage,
    CertificateRead,
    CertificateUpdate,
    SpecCreate,
    SpecPage,
    SpecRead,
    SpecUpdate,
    SupplierCreate,
    SupplierPage,
    SupplierRead,
    SupplierUpdate,
)
from app.services.idempotency_service import IdempotencyService
from app.services.product_certificate_service import ProductCertificateService
from app.services.product_spec_service import ProductSpecService
from app.services.product_supplier_service import ProductSupplierService

router = APIRouter(prefix="/products", tags=["products"])

READ = [Depends(require(Permission.MASTER_READ))]
WRITE = [Depends(require(Permission.MASTER_WRITE))]

Specs = Annotated[ProductSpecService, Depends(get_product_spec_service)]
Certificates = Annotated[ProductCertificateService, Depends(get_product_certificate_service)]
Suppliers = Annotated[ProductSupplierService, Depends(get_product_supplier_service)]
Idempotency = Annotated[IdempotencyService, Depends(get_idempotency_service)]
IncludeArchived = Annotated[
    bool, Query(description="Also list archived records (workspace admins).")
]
Limit = Annotated[int | None, Query(ge=1, le=200)]

# ---------------------------------------------------------------- specifications


@router.get(
    "/{product_id}/specs",
    response_model=SpecPage,
    dependencies=READ,
    summary="Specification versions of the product, by grade",
    openapi_extra=screens("PRD-03e", "PRD-06"),
)
async def list_product_specs(
    product_id: uuid.UUID,
    service: Specs,
    grade: Annotated[str | None, Query(max_length=100)] = None,
    spec_status: Annotated[SpecStatus | None, Query(alias="status")] = None,
    include_archived: IncludeArchived = False,
    cursor: str | None = None,
    limit: Limit = None,
) -> SpecPage:
    return await service.list(
        product_id,
        grade=grade,
        status=spec_status,
        include_archived=include_archived,
        cursor=cursor,
        limit=limit,
    )


@router.post(
    "/{product_id}/specs",
    response_model=SpecRead,
    status_code=status.HTTP_201_CREATED,
    dependencies=WRITE,
    summary="Add a specification version (a draft)",
    openapi_extra=screens("PRD-03e", "PRD-06"),
)
async def create_product_spec(
    product_id: uuid.UUID,
    body: SpecCreate,
    request: Request,
    response: Response,
    service: Specs,
    idempotency: Idempotency,
    idempotency_key: Annotated[str | None, Header()] = None,
) -> SpecRead:
    spec = await idempotency.run(
        idempotency_key,
        method="POST",
        path=request.url.path,
        body=body,
        status=status.HTTP_201_CREATED,
        call=lambda: service.create(product_id, body),
        model=SpecRead,
    )
    response.headers["ETag"] = etag_for(spec.version)
    return spec


@router.get(
    "/{product_id}/specs/{spec_id}",
    response_model=SpecRead,
    dependencies=READ,
    summary="One specification version with its parameters",
    openapi_extra=screens("PRD-03e", "PRD-06"),
)
async def get_product_spec(
    product_id: uuid.UUID, spec_id: uuid.UUID, response: Response, service: Specs
) -> SpecRead:
    spec = await service.get(product_id, spec_id)
    response.headers["ETag"] = etag_for(spec.version)
    return spec


@router.patch(
    "/{product_id}/specs/{spec_id}",
    response_model=SpecRead,
    dependencies=WRITE,
    summary="Change a draft specification, or put it in force (`status: active`)",
    description=(
        "A version in force or superseded only takes a new title or notes: create a new version "
        "to change its parameters."
    ),
    openapi_extra=screens("PRD-03e", "PRD-06"),
)
async def update_product_spec(
    product_id: uuid.UUID,
    spec_id: uuid.UUID,
    body: SpecUpdate,
    response: Response,
    service: Specs,
    if_match: Annotated[str | None, Header()] = None,
) -> SpecRead:
    spec = await service.update(
        product_id, spec_id, body, expected_version=parse_if_match(if_match)
    )
    response.headers["ETag"] = etag_for(spec.version)
    return spec


@router.delete(
    "/{product_id}/specs/{spec_id}",
    status_code=status.HTTP_204_NO_CONTENT,
    dependencies=WRITE,
    summary="Archive a specification version (409 while inspections use it)",
    openapi_extra=screens("PRD-03e", "PRD-06"),
)
async def delete_product_spec(
    product_id: uuid.UUID,
    spec_id: uuid.UUID,
    service: Specs,
    if_match: Annotated[str | None, Header()] = None,
) -> None:
    await service.archive(product_id, spec_id, expected_version=parse_if_match(if_match))


# ---------------------------------------------------------------- certificates and SDS


@router.get(
    "/{product_id}/certificates",
    response_model=CertificatePage,
    dependencies=READ,
    summary="Certificates and safety data sheets of the product, with a status per type",
    openapi_extra=screens("PRD-03f"),
)
async def list_product_certificates(
    product_id: uuid.UUID,
    service: Certificates,
    certificate_type: CertificateType | None = None,
    expires_before: Annotated[
        date | None, Query(description="Only certificates expiring on or before this date.")
    ] = None,
    include_archived: IncludeArchived = False,
    cursor: str | None = None,
    limit: Limit = None,
) -> CertificatePage:
    return await service.list(
        product_id,
        certificate_type=certificate_type,
        expires_before=expires_before,
        include_archived=include_archived,
        cursor=cursor,
        limit=limit,
    )


@router.post(
    "/{product_id}/certificates",
    response_model=CertificateRead,
    status_code=status.HTTP_201_CREATED,
    dependencies=WRITE,
    summary="Add a certificate or safety data sheet (expiry reminders are scheduled)",
    openapi_extra=screens("PRD-03f"),
)
async def create_product_certificate(
    product_id: uuid.UUID,
    body: CertificateCreate,
    request: Request,
    response: Response,
    service: Certificates,
    idempotency: Idempotency,
    idempotency_key: Annotated[str | None, Header()] = None,
) -> CertificateRead:
    cert = await idempotency.run(
        idempotency_key,
        method="POST",
        path=request.url.path,
        body=body,
        status=status.HTTP_201_CREATED,
        call=lambda: service.create(product_id, body),
        model=CertificateRead,
    )
    response.headers["ETag"] = etag_for(cert.version)
    return cert


@router.get(
    "/{product_id}/certificates/{certificate_id}",
    response_model=CertificateRead,
    dependencies=READ,
    summary="One certificate",
    openapi_extra=screens("PRD-03f"),
)
async def get_product_certificate(
    product_id: uuid.UUID, certificate_id: uuid.UUID, response: Response, service: Certificates
) -> CertificateRead:
    cert = await service.get(product_id, certificate_id)
    response.headers["ETag"] = etag_for(cert.version)
    return cert


@router.patch(
    "/{product_id}/certificates/{certificate_id}",
    response_model=CertificateRead,
    dependencies=WRITE,
    summary="Change a certificate (a new expiry date reschedules its reminders)",
    openapi_extra=screens("PRD-03f"),
)
async def update_product_certificate(
    product_id: uuid.UUID,
    certificate_id: uuid.UUID,
    body: CertificateUpdate,
    response: Response,
    service: Certificates,
    if_match: Annotated[str | None, Header()] = None,
) -> CertificateRead:
    cert = await service.update(
        product_id, certificate_id, body, expected_version=parse_if_match(if_match)
    )
    response.headers["ETag"] = etag_for(cert.version)
    return cert


@router.delete(
    "/{product_id}/certificates/{certificate_id}",
    status_code=status.HTTP_204_NO_CONTENT,
    dependencies=WRITE,
    summary="Archive a certificate (its reminders stop)",
    openapi_extra=screens("PRD-03f"),
)
async def delete_product_certificate(
    product_id: uuid.UUID,
    certificate_id: uuid.UUID,
    service: Certificates,
    if_match: Annotated[str | None, Header()] = None,
) -> None:
    await service.archive(product_id, certificate_id, expected_version=parse_if_match(if_match))


# ---------------------------------------------------------------- approved suppliers


@router.get(
    "/{product_id}/suppliers",
    response_model=SupplierPage,
    dependencies=READ,
    summary="Suppliers of the product, their approval, last price, lead time and MOQ",
    openapi_extra=screens("PRD-03g"),
)
async def list_product_suppliers(
    product_id: uuid.UUID,
    service: Suppliers,
    approval_status: SupplierApproval | None = None,
    include_archived: IncludeArchived = False,
    cursor: str | None = None,
    limit: Limit = None,
) -> SupplierPage:
    return await service.list(
        product_id,
        approval_status=approval_status,
        include_archived=include_archived,
        cursor=cursor,
        limit=limit,
    )


@router.post(
    "/{product_id}/suppliers",
    response_model=SupplierRead,
    status_code=status.HTTP_201_CREATED,
    dependencies=WRITE,
    summary="Add a supplier to the product",
    openapi_extra=screens("PRD-03g"),
)
async def create_product_supplier(
    product_id: uuid.UUID,
    body: SupplierCreate,
    request: Request,
    response: Response,
    service: Suppliers,
    idempotency: Idempotency,
    idempotency_key: Annotated[str | None, Header()] = None,
) -> SupplierRead:
    row = await idempotency.run(
        idempotency_key,
        method="POST",
        path=request.url.path,
        body=body,
        status=status.HTTP_201_CREATED,
        call=lambda: service.create(product_id, body),
        model=SupplierRead,
    )
    response.headers["ETag"] = etag_for(row.version)
    return row


@router.get(
    "/{product_id}/suppliers/{product_supplier_id}",
    response_model=SupplierRead,
    dependencies=READ,
    summary="One supplier of the product",
    openapi_extra=screens("PRD-03g"),
)
async def get_product_supplier(
    product_id: uuid.UUID, product_supplier_id: uuid.UUID, response: Response, service: Suppliers
) -> SupplierRead:
    row = await service.get(product_id, product_supplier_id)
    response.headers["ETag"] = etag_for(row.version)
    return row


@router.patch(
    "/{product_id}/suppliers/{product_supplier_id}",
    response_model=SupplierRead,
    dependencies=WRITE,
    summary="Change a product supplier (approval, price, lead time, MOQ, preferred)",
    openapi_extra=screens("PRD-03g"),
)
async def update_product_supplier(
    product_id: uuid.UUID,
    product_supplier_id: uuid.UUID,
    body: SupplierUpdate,
    response: Response,
    service: Suppliers,
    if_match: Annotated[str | None, Header()] = None,
) -> SupplierRead:
    row = await service.update(
        product_id, product_supplier_id, body, expected_version=parse_if_match(if_match)
    )
    response.headers["ETag"] = etag_for(row.version)
    return row


@router.delete(
    "/{product_id}/suppliers/{product_supplier_id}",
    status_code=status.HTTP_204_NO_CONTENT,
    dependencies=WRITE,
    summary="Remove a supplier from the product (archived)",
    openapi_extra=screens("PRD-03g"),
)
async def delete_product_supplier(
    product_id: uuid.UUID,
    product_supplier_id: uuid.UUID,
    service: Suppliers,
    if_match: Annotated[str | None, Header()] = None,
) -> None:
    await service.archive(
        product_id, product_supplier_id, expected_version=parse_if_match(if_match)
    )


# Where app/api/v1/router.py includes this module's routers (#799).
ROUTER_ORDER: Final[int] = 210
