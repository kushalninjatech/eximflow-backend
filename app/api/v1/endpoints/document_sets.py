"""Document sets — thin endpoints (ADR 0357, DOC-10). `trade:read` to read, `documents:write` to
write; sending also needs `approvals:decide`, because the person's send is the approval (as on
`POST /messages`, ADR 0096). Responses carry the set's `ETag`; PATCH, DELETE and merge need
`If-Match`; create and send take an `Idempotency-Key`."""

from __future__ import annotations

import uuid
from typing import Annotated, Final

from fastapi import APIRouter, Depends, Header, Query, Request, Response, status

from app.api.deps import (
    get_document_reissue_service,
    get_document_set_service,
    get_idempotency_service,
    require,
)
from app.api.screens import screens
from app.core.http import etag_for, parse_if_match
from app.core.permissions import Permission
from app.schemas.document_set import (
    DocumentSetCreate,
    DocumentSetPage,
    DocumentSetRead,
    DocumentSetReissueRead,
    DocumentSetSend,
    DocumentSetUpdate,
)
from app.schemas.messaging import OutboundMessageRead
from app.services.document_reissue_service import DocumentReissueService
from app.services.document_set_service import DocumentSetService
from app.services.idempotency_service import IdempotencyService

router = APIRouter(prefix="/document-sets", tags=["documents"])

READ = [Depends(require(Permission.TRADE_READ))]
WRITE = [Depends(require(Permission.DOCUMENTS_WRITE))]
SEND = [Depends(require(Permission.DOCUMENTS_WRITE)), Depends(require(Permission.APPROVALS_DECIDE))]

Service = Annotated[DocumentSetService, Depends(get_document_set_service)]
Idempotency = Annotated[IdempotencyService, Depends(get_idempotency_service)]
IfMatch = Annotated[str | None, Header()]
IdempotencyKey = Annotated[str | None, Header()]


@router.get(
    "",
    response_model=DocumentSetPage,
    dependencies=READ,
    operation_id="list_document_sets",
    summary="List document sets",
    description="Live sets, newest first; `shipment_id` narrows to one shipment.",
    openapi_extra=screens("DOC-10"),
)
async def list_document_sets(
    service: Service,
    shipment_id: uuid.UUID | None = None,
    cursor: str | None = None,
    limit: Annotated[int | None, Query(ge=1, le=200)] = None,
) -> DocumentSetPage:
    return await service.list(shipment_id=shipment_id, cursor=cursor, limit=limit)


@router.post(
    "",
    response_model=DocumentSetRead,
    status_code=status.HTTP_201_CREATED,
    dependencies=WRITE,
    operation_id="create_document_set",
    summary="Create a document set",
    description=(
        "Documents of one shipment, in the order given (positions 1..n), each with originals and"
        " copies. 422 `set_document_foreign` for a document of another shipment (or unknown or"
        " archived), 422 `set_item_duplicate` for a document listed twice."
    ),
    openapi_extra=screens("DOC-10"),
)
async def create_document_set(
    body: DocumentSetCreate,
    request: Request,
    response: Response,
    service: Service,
    idempotency: Idempotency,
    idempotency_key: IdempotencyKey = None,
) -> DocumentSetRead:
    created = await idempotency.run(
        idempotency_key,
        method="POST",
        path=request.url.path,
        body=body,
        status=status.HTTP_201_CREATED,
        call=lambda: service.create(body),
        model=DocumentSetRead,
    )
    response.headers["ETag"] = etag_for(created.version)
    return created


@router.get(
    "/{set_id}",
    response_model=DocumentSetRead,
    dependencies=READ,
    operation_id="get_document_set",
    summary="Get a document set",
    openapi_extra=screens("DOC-10"),
)
async def get_document_set(
    set_id: uuid.UUID, response: Response, service: Service
) -> DocumentSetRead:
    found = await service.get(set_id)
    response.headers["ETag"] = etag_for(found.version)
    return found


@router.patch(
    "/{set_id}",
    response_model=DocumentSetRead,
    dependencies=WRITE,
    operation_id="update_document_set",
    summary="Change a document set",
    description=(
        "Fields left out stay as they are; `items`, when sent, replaces the whole list. A change"
        " to the name, purpose, LC or items puts a merged set back to `draft`."
    ),
    openapi_extra=screens("DOC-10"),
)
async def update_document_set(
    set_id: uuid.UUID,
    body: DocumentSetUpdate,
    response: Response,
    service: Service,
    if_match: IfMatch = None,
) -> DocumentSetRead:
    updated = await service.update(set_id, body, expected_version=parse_if_match(if_match))
    response.headers["ETag"] = etag_for(updated.version)
    return updated


@router.post(
    "/{set_id}/merge",
    response_model=DocumentSetRead,
    dependencies=WRITE,
    operation_id="merge_document_set",
    summary="Merge a document set into one PDF",
    description=(
        "A cover page listing the items with originals and copies, then every item's file in"
        " order, stored as a `DOCUMENT_SET` document (`merged_document_id`). 409"
        " `set_has_drafts` when a bank presentation holds a document that isn't finalised."
    ),
    openapi_extra=screens("DOC-10"),
)
async def merge_document_set(
    set_id: uuid.UUID, response: Response, service: Service, if_match: IfMatch = None
) -> DocumentSetRead:
    merged = await service.merge(set_id, expected_version=parse_if_match(if_match))
    response.headers["ETag"] = etag_for(merged.version)
    return merged


@router.post(
    "/{set_id}/send",
    response_model=OutboundMessageRead,
    status_code=status.HTTP_202_ACCEPTED,
    dependencies=SEND,
    operation_id="send_document_set",
    summary="Send a merged document set",
    description=(
        "A message from the shipment (`POST /messages`) with the merged PDF attached, to a party"
        " and its contacts from master data. It goes through the outbox with its undo window;"
        " the person's send is the approval. 409 `set_not_merged` when the set isn't merged or"
        " changed since; 422 `channel_unavailable` for `portal`."
    ),
    openapi_extra=screens("DOC-10"),
)
async def send_document_set(
    set_id: uuid.UUID,
    body: DocumentSetSend,
    request: Request,
    service: Service,
    idempotency: Idempotency,
    idempotency_key: IdempotencyKey = None,
) -> OutboundMessageRead:
    return await idempotency.run(
        idempotency_key,
        method="POST",
        path=request.url.path,
        body=body,
        status=status.HTTP_202_ACCEPTED,
        call=lambda: service.send(set_id, body),
        model=OutboundMessageRead,
    )


@router.delete(
    "/{set_id}",
    status_code=status.HTTP_204_NO_CONTENT,
    dependencies=WRITE,
    operation_id="archive_document_set",
    summary="Archive a document set",
    openapi_extra=screens("DOC-10"),
)
async def archive_document_set(
    set_id: uuid.UUID, service: Service, if_match: IfMatch = None
) -> None:
    await service.archive(set_id, expected_version=parse_if_match(if_match))


# --- #681 reissue (ADR 0711)
@router.post(
    "/{set_id}/reissue",
    response_model=DocumentSetReissueRead,
    dependencies=WRITE,
    operation_id="reissue_document_set",
    summary="Reissue every out-of-date document of a set",
    description=(
        "Each issued, current, out-of-date generated document is drafted again from today's"
        " master data and its item is swapped to the new version (position, originals and copies"
        " stay); the set goes back to `draft`. One transaction: a failing item changes nothing"
        " (its `document_id` is in the error details). 409 `nothing_out_of_date`."
    ),
    openapi_extra=screens("DOC-10", "DOC-12"),
)
async def reissue_document_set(
    set_id: uuid.UUID,
    request: Request,
    response: Response,
    service: Annotated[DocumentReissueService, Depends(get_document_reissue_service)],
    idempotency: Idempotency,
    if_match: IfMatch = None,
    idempotency_key: IdempotencyKey = None,
) -> DocumentSetReissueRead:
    result = await idempotency.run(
        idempotency_key,
        method="POST",
        path=request.url.path,
        body=None,
        status=status.HTTP_200_OK,
        call=lambda: service.reissue_set(set_id, if_match=if_match, doc_date=None),
        model=DocumentSetReissueRead,
    )
    response.headers["ETag"] = etag_for(result.document_set.version)
    return result


# --- end #681 reissue


# Where app/api/v1/router.py includes this module's routers (#799).
ROUTER_ORDER: Final[int] = 1340
