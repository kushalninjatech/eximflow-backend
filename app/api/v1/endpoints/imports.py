"""Excel/CSV import endpoints — thin: upload -> mapping proposal -> confirm -> results."""

from __future__ import annotations

import uuid
from typing import Annotated

from fastapi import APIRouter, Depends, File, Form, Query, UploadFile, status

from app.api.deps import get_import_service, require
from app.api.screens import screens
from app.core import copy
from app.core.config import get_settings
from app.core.exceptions import BadRequestError
from app.core.integration_constants import ImportKind
from app.core.permissions import Permission
from app.schemas.imports import ConfirmMapping, ImportRead, ImportResult
from app.schemas.pagination import Page
from app.services.import_service import ImportService

router = APIRouter(prefix="/imports", tags=["imports"])

WRITE = [Depends(require(Permission.MASTER_WRITE))]


@router.post(
    "",
    response_model=ImportRead,
    status_code=status.HTTP_201_CREATED,
    dependencies=WRITE,
    openapi_extra=screens("IMX-02"),
)
async def upload(
    file: Annotated[UploadFile, File()],
    kind: Annotated[ImportKind, Form()] = ImportKind.PARTIES,
    service: ImportService = Depends(get_import_service),
) -> ImportRead:
    limit = get_settings().import_max_bytes
    data = await file.read(limit + 1)
    if len(data) > limit:
        raise BadRequestError(copy.IMPORTS["too_large"].format(limit_mb=limit // (1024 * 1024)))
    return await service.create(kind=kind, filename=file.filename or "upload", data=data)


@router.get(
    "", response_model=Page[ImportRead], dependencies=WRITE, openapi_extra=screens("IMX-02")
)
async def list_imports(
    cursor: str | None = None,
    limit: Annotated[int | None, Query(ge=1, le=200)] = None,
    service: ImportService = Depends(get_import_service),
) -> Page[ImportRead]:
    return await service.list(cursor=cursor, limit=limit)


@router.get(
    "/{import_id}", response_model=ImportResult, dependencies=WRITE, openapi_extra=screens("IMX-02")
)
async def get_import(
    import_id: uuid.UUID, service: ImportService = Depends(get_import_service)
) -> ImportResult:
    return await service.get(import_id)


@router.post(
    "/{import_id}/confirm-mapping",
    response_model=ImportResult,
    dependencies=WRITE,
    openapi_extra=screens("IMX-02"),
)
async def confirm_mapping(
    import_id: uuid.UUID, body: ConfirmMapping, service: ImportService = Depends(get_import_service)
) -> ImportResult:
    return await service.confirm(import_id, body)
