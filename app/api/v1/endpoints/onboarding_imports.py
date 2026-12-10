"""Onboarding import endpoints (IMX-05, ADR 0724) — thin. A batch of a new customer's old files:
start it, upload files, follow the reading, download a file, close it. Every route needs
`master:write`, as the spreadsheet import wizard does."""

from __future__ import annotations

import uuid
from typing import Annotated

from fastapi import APIRouter, Depends, File, Header, Query, Request, Response, UploadFile, status
from pydantic import BaseModel

from app.api.deps import get_idempotency_service, get_onboarding_import_service, require
from app.api.screens import screens
from app.core.http import etag_for, parse_if_match
from app.core.onboarding_constants import FileStatus
from app.core.permissions import Permission
from app.schemas.onboarding_import import (
    OnboardingFileRead,
    OnboardingImportCreate,
    OnboardingImportRead,
)
from app.schemas.pagination import Page
from app.services.idempotency_service import IdempotencyService
from app.services.onboarding_import_service import OnboardingImportService

router = APIRouter(prefix="/onboarding-imports", tags=["onboarding import"])

WRITE = [Depends(require(Permission.MASTER_WRITE))]
SCREENS = screens("IMX-05")


class OnboardingFilesAdded(BaseModel):
    # One per uploaded file, in upload order; a file already in the import returns its row.
    items: list[OnboardingFileRead]


@router.post(
    "",
    response_model=OnboardingImportRead,
    status_code=status.HTTP_201_CREATED,
    dependencies=WRITE,
    openapi_extra=SCREENS,
    summary="Start an import from old documents",
)
async def create_onboarding_import(
    body: OnboardingImportCreate,
    request: Request,
    response: Response,
    idempotency_key: Annotated[str | None, Header()] = None,
    service: OnboardingImportService = Depends(get_onboarding_import_service),
    idempotency: IdempotencyService = Depends(get_idempotency_service),
) -> OnboardingImportRead:
    """A new batch: open, the workspace's country, the AI budget from settings."""
    batch = await idempotency.run(
        idempotency_key,
        method="POST",
        path=request.url.path,
        body=body,
        status=status.HTTP_201_CREATED,
        call=lambda: service.create(body),
        model=OnboardingImportRead,
        reload=service.get,
    )
    response.headers["ETag"] = etag_for(batch.version)
    return batch


@router.get(
    "",
    response_model=Page[OnboardingImportRead],
    dependencies=WRITE,
    openapi_extra=SCREENS,
    summary="List imports from old documents",
)
async def list_onboarding_imports(
    cursor: str | None = None,
    limit: Annotated[int | None, Query(ge=1, le=200)] = None,
    service: OnboardingImportService = Depends(get_onboarding_import_service),
) -> Page[OnboardingImportRead]:
    """Newest first."""
    return await service.list(cursor=cursor, limit=limit)


@router.get(
    "/{onboarding_import_id}",
    response_model=OnboardingImportRead,
    dependencies=WRITE,
    openapi_extra=SCREENS,
    summary="Get an import from old documents",
)
async def get_onboarding_import(
    onboarding_import_id: uuid.UUID,
    response: Response,
    service: OnboardingImportService = Depends(get_onboarding_import_service),
) -> OnboardingImportRead:
    """The batch with its file and proposal counts and whether AI reading is on."""
    batch = await service.get(onboarding_import_id)
    response.headers["ETag"] = etag_for(batch.version)
    return batch


@router.post(
    "/{onboarding_import_id}/files",
    response_model=OnboardingFilesAdded,
    status_code=status.HTTP_201_CREATED,
    dependencies=WRITE,
    openapi_extra=SCREENS,
    summary="Upload files to an import from old documents",
)
async def upload_onboarding_files(
    onboarding_import_id: uuid.UUID,
    files: Annotated[list[UploadFile] | None, File()] = None,
    service: OnboardingImportService = Depends(get_onboarding_import_service),
) -> OnboardingFilesAdded:
    """PDFs, images, Excel/CSV and Tally XML exports. Each file is scanned and classified on its
    own: a bad file gets a `failed` row with its reason (and isn't kept) while the others are
    queued for reading."""
    items = await service.upload(onboarding_import_id, files or [])
    return OnboardingFilesAdded(items=items)


@router.get(
    "/{onboarding_import_id}/files",
    response_model=Page[OnboardingFileRead],
    dependencies=WRITE,
    openapi_extra=SCREENS,
    summary="List the files of an import from old documents",
)
async def list_onboarding_files(
    onboarding_import_id: uuid.UUID,
    status: FileStatus | None = None,
    cursor: str | None = None,
    limit: Annotated[int | None, Query(ge=1, le=200)] = None,
    service: OnboardingImportService = Depends(get_onboarding_import_service),
) -> Page[OnboardingFileRead]:
    """In upload order, with each file's progress."""
    return await service.files(onboarding_import_id, status=status, cursor=cursor, limit=limit)


@router.get(
    "/{onboarding_import_id}/files/{file_id}/content",
    response_class=Response,
    dependencies=WRITE,
    openapi_extra=SCREENS,
    summary="Download a file of an import from old documents",
    responses={200: {"content": {"application/octet-stream": {}}}},
)
async def get_onboarding_file_content(
    onboarding_import_id: uuid.UUID,
    file_id: uuid.UUID,
    service: OnboardingImportService = Depends(get_onboarding_import_service),
) -> Response:
    """The uploaded bytes as an attachment (never rendered inline); 404 `file_not_stored` for a
    file that wasn't kept."""
    content = await service.content(onboarding_import_id, file_id)
    return Response(
        content=content.data,
        media_type=content.media_type,
        headers={
            "Content-Disposition": content.disposition,
            "X-Content-Type-Options": "nosniff",
            "Cache-Control": "private, no-store",
        },
    )


@router.post(
    "/{onboarding_import_id}/close",
    response_model=OnboardingImportRead,
    dependencies=WRITE,
    openapi_extra=SCREENS,
    summary="Close an import from old documents",
)
async def close_onboarding_import(
    onboarding_import_id: uuid.UUID,
    response: Response,
    if_match: Annotated[str | None, Header()] = None,
    service: OnboardingImportService = Depends(get_onboarding_import_service),
) -> OnboardingImportRead:
    """The end state; refused (409 `onboarding_import_reading`) while files are being read."""
    batch = await service.close(onboarding_import_id, parse_if_match(if_match))
    response.headers["ETag"] = etag_for(batch.version)
    return batch
