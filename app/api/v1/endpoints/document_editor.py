"""The data behind a generated document, finalising, revising, versions and diffs — thin
(DOC-04, DOC-06, DOC-07, DOC-08; ADR 0095).

Reads need `trade:read`; changing data and revising need `documents:write`; finalising needs
`documents:finalize` (the people who may approve "finalize document" in Approvals).
"""

from __future__ import annotations

import uuid
from typing import Annotated, Final

from fastapi import APIRouter, Depends, Header, Query, Response, status

from app.api.deps import (
    get_current_user,
    get_document_editor_service,
    get_signing_service,
    require,
)
from app.api.screens import screens
from app.core.http import etag_for, parse_if_match
from app.core.permissions import Permission
from app.schemas.auth import CurrentUser
from app.schemas.document_editor import (
    DocumentDataRead,
    DocumentDataUpdate,
    DocumentDiffRead,
    DocumentVersionRead,
    FinalizeRequest,
    FinalizeResult,
    ReviseRequest,
    RevisionRead,
)
from app.services.document_editor_service import DocumentEditorService
from app.services.signing_service import SigningService

router = APIRouter(prefix="/documents", tags=["documents"])

READ = [Depends(require(Permission.TRADE_READ))]
WRITE = [Depends(require(Permission.DOCUMENTS_WRITE))]


@router.get(
    "/{document_id}/data",
    response_model=DocumentDataRead,
    dependencies=READ,
    openapi_extra=screens("DOC-04"),
)
async def get_document_data(
    document_id: uuid.UUID,
    response: Response,
    service: DocumentEditorService = Depends(get_document_editor_service),
) -> DocumentDataRead:
    """What a generated document prints: master data, the changes a person made over it (with
    who, when and old -> new) and the document check's findings."""
    data = await service.data(document_id)
    response.headers["ETag"] = etag_for(data.version)
    return data


@router.put(
    "/{document_id}/data",
    response_model=DocumentDataRead,
    dependencies=WRITE,
    openapi_extra=screens("DOC-04"),
)
async def update_document_data(
    document_id: uuid.UUID,
    body: DocumentDataUpdate,
    response: Response,
    if_match: Annotated[str | None, Header()] = None,
    service: DocumentEditorService = Depends(get_document_editor_service),
) -> DocumentDataRead:
    """Replace the changes over master data of a draft; it is rendered and checked again."""
    data = await service.update_data(document_id, body, expected_version=parse_if_match(if_match))
    response.headers["ETag"] = etag_for(data.version)
    return data


@router.post(
    "/{document_id}/finalize",
    response_model=FinalizeResult,
    dependencies=[Depends(require(Permission.DOCUMENTS_FINALIZE))],
    openapi_extra=screens("DOC-06", "DOC-07"),
)
async def finalize_document(
    document_id: uuid.UUID,
    body: FinalizeRequest | None = None,
    current: CurrentUser = Depends(get_current_user),
    service: DocumentEditorService = Depends(get_document_editor_service),
    signing: SigningService = Depends(get_signing_service),
) -> FinalizeResult:
    """Lock the document. Refused while a blocking finding of the document check is open.

    With `sign`, the finalised PDF is also signed with the signatory's certificate (ADR 0362) by
    that signatory's member or an owner; the signed file is the next version (`signed: true`)."""
    if body is not None and body.sign is not None:
        return await service.finalize_and_sign(document_id, current, body.sign, signing)
    return await service.finalize(document_id, current)


@router.post(
    "/{document_id}/revise",
    response_model=RevisionRead,
    status_code=status.HTTP_201_CREATED,
    dependencies=WRITE,
    openapi_extra=screens("DOC-06", "DOC-07"),
)
async def revise_document(
    document_id: uuid.UUID,
    body: ReviseRequest,
    service: DocumentEditorService = Depends(get_document_editor_service),
) -> RevisionRead:
    """A new version of a finalised generated document, same number; the old one stays locked."""
    return await service.revise(document_id, body.reason, body.declaration_amendment_event_id)


@router.get(
    "/{document_id}/versions",
    response_model=list[DocumentVersionRead],
    dependencies=READ,
    openapi_extra=screens("DOC-08"),
)
async def list_document_versions(
    document_id: uuid.UUID,
    service: DocumentEditorService = Depends(get_document_editor_service),
) -> list[DocumentVersionRead]:
    return await service.versions(document_id)


@router.get(
    "/{document_id}/diff",
    response_model=DocumentDiffRead,
    dependencies=READ,
    openapi_extra=screens("DOC-08"),
)
async def diff_document_versions(
    document_id: uuid.UUID,
    against: Annotated[
        uuid.UUID | None, Query(description="Another version; default the one it replaced")
    ] = None,
    service: DocumentEditorService = Depends(get_document_editor_service),
) -> DocumentDiffRead:
    return await service.diff(document_id, against)


# Where app/api/v1/router.py includes this module's routers (#799).
ROUTER_ORDER: Final[int] = 300
