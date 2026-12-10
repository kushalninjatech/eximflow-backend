"""Excel/CSV import endpoints — thin. The wizard (IMX-02, ADR 0106): template -> upload -> map
columns -> fix invalid rows -> confirm -> result."""

from __future__ import annotations

import uuid
from typing import Annotated, Final

from fastapi import (
    APIRouter,
    Depends,
    File,
    Form,
    Header,
    Path,
    Query,
    Response,
    UploadFile,
    status,
)

from app.api.deps import get_import_service, require_any
from app.api.screens import screens
from app.core import copy
from app.core.config import get_settings
from app.core.exceptions import BadRequestError
from app.core.http import etag_for, parse_if_match
from app.core.integration_constants import (
    ImportKind,
    ImportRowStatus,
    ImportTemplateFormat,
)
from app.core.permissions import Permission
from app.schemas.imports import (
    ConfirmMapping,
    ImportRead,
    ImportRowRead,
    ImportRowUpdate,
    ImportTemplate,
)
from app.schemas.pagination import Page
from app.services.import_service import ImportService
from app.services.imports.templates import XLSX_MEDIA

router = APIRouter(prefix="/imports", tags=["imports"])

# Each import kind needs its own permission, checked by the service (ADR 0112 §8): master data
# and price lists `master:write`, orders, shipments and LCs `trade:write`, invoices and
# realisation entries `finance:write`.
WRITE = [
    Depends(require_any(Permission.MASTER_WRITE, Permission.TRADE_WRITE, Permission.FINANCE_WRITE))
]


@router.get(
    "/templates/{kind}",
    response_model=ImportTemplate,
    dependencies=WRITE,
    responses={200: {"content": {XLSX_MEDIA: {}, "text/csv": {}}}},
    openapi_extra=screens("IMX-02"),
)
async def get_import_template(
    kind: ImportKind,
    format: ImportTemplateFormat = ImportTemplateFormat.XLSX,
    service: ImportService = Depends(get_import_service),
) -> ImportTemplate | Response:
    """The kind's template: an Excel or CSV file with the headers we recognise, one synthetic
    example row and (Excel) a Notes sheet; `format=json` gives the same columns as data, for
    the wizard's map step."""
    result = service.template(kind, format)
    if isinstance(result, ImportTemplate):
        return result
    return Response(
        content=result.data,
        media_type=result.media_type,
        headers={
            "Content-Disposition": f'attachment; filename="{result.filename}"',
            "X-Content-Type-Options": "nosniff",
        },
    )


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
    "/{import_id}", response_model=ImportRead, dependencies=WRITE, openapi_extra=screens("IMX-02")
)
async def get_import(
    import_id: uuid.UUID, service: ImportService = Depends(get_import_service)
) -> ImportRead:
    """The import with its mapping and how many rows are valid, invalid, duplicate or created;
    the rows themselves are paged by `GET /imports/{import_id}/rows`."""
    return await service.get(import_id)


@router.post(
    "/{import_id}/confirm-mapping",
    response_model=ImportRead,
    dependencies=WRITE,
    openapi_extra=screens("IMX-02"),
)
async def confirm_mapping(
    import_id: uuid.UUID, body: ConfirmMapping, service: ImportService = Depends(get_import_service)
) -> ImportRead:
    """Confirm which field each column holds; every row is then checked (valid, invalid or
    duplicate) and nothing is created yet. Can be sent again until the import is confirmed."""
    return await service.confirm_mapping(import_id, body)


@router.get(
    "/{import_id}/rows",
    response_model=Page[ImportRowRead],
    dependencies=WRITE,
    openapi_extra=screens("IMX-02"),
)
async def list_import_rows(
    import_id: uuid.UUID,
    status: Annotated[
        list[ImportRowStatus] | None, Query(description="Only rows in these statuses.")
    ] = None,
    cursor: str | None = None,
    limit: Annotated[int | None, Query(ge=1, le=200)] = None,
    service: ImportService = Depends(get_import_service),
) -> Page[ImportRowRead]:
    """Rows in spreadsheet order with their values and per-field errors
    (`?status=invalid` lists what needs fixing)."""
    return await service.list_rows(import_id, statuses=status, cursor=cursor, limit=limit)


@router.patch(
    "/{import_id}/rows/{row_number}",
    response_model=ImportRowRead,
    dependencies=WRITE,
    openapi_extra=screens("IMX-02"),
)
async def update_import_row(
    import_id: uuid.UUID,
    row_number: Annotated[int, Path(ge=1, le=1_000_000)],
    body: ImportRowUpdate,
    response: Response,
    if_match: Annotated[str | None, Header()] = None,
    service: ImportService = Depends(get_import_service),
) -> ImportRowRead:
    """Fix a row: a value per field (it replaces the uploaded cell; null clears it). The row is
    checked again at once. `If-Match` is the row's `version`."""
    row = await service.update_row(
        import_id, row_number, body, expected_version=parse_if_match(if_match)
    )
    response.headers["ETag"] = etag_for(row.version)
    return row


@router.post(
    "/{import_id}/confirm",
    response_model=ImportRead,
    dependencies=WRITE,
    openapi_extra=screens("IMX-02"),
)
async def confirm_import(
    import_id: uuid.UUID, service: ImportService = Depends(get_import_service)
) -> ImportRead:
    """Import the valid rows. Safe to repeat: rows already imported are skipped, so a second
    confirm creates nothing; rows fixed since the last confirm are imported."""
    return await service.confirm(import_id)


# Where app/api/v1/router.py includes this module's routers (#799).
ROUTER_ORDER: Final[int] = 670
