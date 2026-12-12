"""Files on any record (W-07): list and upload under `/files`; a file's link to a record (attach
an existing document, relabel, remove) is `/file-links/{file_link_id}` (ADR 0081 path scheme).
Downloads and page previews go through `/documents/{id}/download` and `/documents/{id}/pages`."""

from __future__ import annotations

import uuid
from typing import Annotated, Final

from fastapi import APIRouter, Depends, File, Form, Query, Response, UploadFile, status
from fastapi.exceptions import RequestValidationError
from pydantic import ValidationError

from app.api.deps import get_file_service
from app.api.screens import screens
from app.api.uploads import read_capped
from app.core.config import get_settings
from app.core.subjects import SubjectType
from app.schemas.document import DocumentUploadMeta, UploadedFile
from app.schemas.pagination import Page
from app.schemas.records import FileLinkCreate, FileLinkUpdate, FileRead
from app.services.file_service import FileService

router = APIRouter(prefix="/files", tags=["files"])
links_router = APIRouter(prefix="/file-links", tags=["files"])

Service = Annotated[FileService, Depends(get_file_service)]


@router.get(
    "",
    response_model=Page[FileRead],
    summary="Files on a record, newest first",
    openapi_extra=screens("W-07"),
)
async def list_files(
    subject_type: SubjectType,
    subject_id: uuid.UUID,
    service: Service,
    cursor: str | None = None,
    limit: Annotated[int | None, Query(ge=1, le=200)] = None,
) -> Page[FileRead]:
    return await service.list(subject_type, subject_id, cursor=cursor, limit=limit)


@router.post(
    "",
    response_model=FileRead,
    status_code=status.HTTP_201_CREATED,
    responses={200: {"model": FileRead, "description": "This file was already on the record"}},
    summary="Upload a file to a record",
    openapi_extra=screens("W-07"),
)
async def upload_file(
    response: Response,
    service: Service,
    file: Annotated[
        UploadFile, File(description="PDF, PNG, JPEG, TIFF, HEIC, DOCX, XLSX, MSG or EML")
    ],
    subject_type: Annotated[SubjectType, Form()],
    subject_id: Annotated[uuid.UUID, Form()],
    label: Annotated[str | None, Form(max_length=120)] = None,
    document_type_code: Annotated[str | None, Form(max_length=32)] = None,
    doc_number: Annotated[str | None, Form(max_length=100)] = None,
) -> FileRead:
    try:
        meta = DocumentUploadMeta(
            document_type_code=document_type_code or None, doc_number=doc_number or None
        )
    except ValidationError as exc:
        raise RequestValidationError(
            [{**e, "loc": ("body", *e["loc"])} for e in exc.errors(include_url=False)]
        ) from None
    data = await read_capped(file, get_settings().document_max_bytes)
    result, created = await service.upload(
        subject_type,
        subject_id,
        label=(label or "").strip() or None,
        meta=meta,
        file=UploadedFile(file.filename, file.content_type, data),
    )
    if not created:
        response.status_code = status.HTTP_200_OK
    return result


@links_router.post(
    "",
    response_model=FileRead,
    status_code=status.HTTP_201_CREATED,
    summary="Attach an existing document to a record",
    openapi_extra=screens("W-07"),
)
async def link_file(body: FileLinkCreate, service: Service) -> FileRead:
    return await service.link(body)


@links_router.patch(
    "/{file_link_id}",
    response_model=FileRead,
    summary="Change a file's label",
    openapi_extra=screens("W-07"),
)
async def update_file_link(
    file_link_id: uuid.UUID, body: FileLinkUpdate, service: Service
) -> FileRead:
    return await service.update(file_link_id, body)


@links_router.delete(
    "/{file_link_id}",
    status_code=status.HTTP_204_NO_CONTENT,
    summary="Remove a file from a record (the document is kept)",
    openapi_extra=screens("W-07"),
)
async def unlink_file(file_link_id: uuid.UUID, service: Service) -> None:
    await service.unlink(file_link_id)


# Where app/api/v1/router.py includes this module's routers (#799).
ROUTER_ORDER: Final[int] = 700
EXTRA_ROUTERS: Final[tuple[tuple[int, APIRouter], ...]] = ((710, links_router),)
